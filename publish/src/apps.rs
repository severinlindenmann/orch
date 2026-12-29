//! Apps: deploy a bundle, run it as a child process (runner.rs), serve and proxy /a/<name>/.
use crate::db::{self, AppRow, Workspace};
use crate::err::{ApiError, ApiResult};
use crate::runner::{container_mode, run_step, Spec, StepCtx};
use crate::{util, State};
use axum::body::{Body, Bytes};
use axum::extract::{Path, Request, State as St};
use axum::http::{header, StatusCode};
use axum::response::{IntoResponse, Response};
use serde::Deserialize;
use serde_json::{json, Value};
use std::path::{Path as FsPath, PathBuf};
use std::time::{Duration, Instant};

#[derive(Deserialize, Debug)]
pub struct Manifest {
    pub name: String,
    #[serde(default)]
    pub about: String,
    pub stack: String,
    pub start: Option<String>,
    pub health: Option<String>,
    pub test: Option<String>,
    #[serde(default = "none")]
    pub store: String,
    /// "public" (default) | "private" (private network only)
    #[serde(default = "public_reach")]
    pub reach: String,
    /// true (default): needs the app's private link
    pub auth: Option<bool>,
    /// older spelling of `auth = !public`
    pub public: Option<bool>,
}
fn public_reach() -> String {
    "public".into()
}
impl Manifest {
    /// Whether the app needs its private link (`auth`, or the older `public` turned around).
    pub fn needs_auth(&self) -> bool {
        match (self.auth, self.public) {
            (Some(a), _) => a,
            (None, Some(p)) => !p,
            (None, None) => true,
        }
    }
}
fn none() -> String {
    "none".into()
}

fn parse_manifest(dir: &FsPath) -> ApiResult<Manifest> {
    let text = std::fs::read_to_string(dir.join("app.toml"))
        .map_err(|_| ApiError::invalid("The bundle has no app.toml at its top level."))?;
    let m: Manifest = toml::from_str(&text)
        .map_err(|e| ApiError::invalid(format!("app.toml is not valid: {}", e.message())))?;
    let docker_ok = crate::runner::docker_apps_enabled();
    check_manifest(&m, dir, docker_ok)?;
    Ok(m)
}

/// Rules for app.toml; `docker_ok` = container mode AND ORCH_PUBLISH_DOCKER_APPS=1.
fn check_manifest(m: &Manifest, dir: &FsPath, docker_ok: bool) -> ApiResult<()> {
    let bad = |s: &str| Err(ApiError::invalid(format!("app.toml: {s}")));
    if !util::valid_app_name(&m.name) {
        return bad("name must be 2-40 characters: a-z, 0-9 and -, starting and ending with a letter or digit.");
    }
    if !["static", "python", "node", "docker"].contains(&m.stack.as_str()) {
        return bad("stack must be static, python, node or docker.");
    }
    if m.stack == "docker" {
        if !docker_ok {
            return bad("This server doesn't run apps with their own Dockerfile.");
        }
        let Ok(text) = std::fs::read_to_string(dir.join("Dockerfile")) else {
            return bad("docker apps need a Dockerfile at the top of the bundle.");
        };
        if let Err(e) = crate::runner::check_dockerfile(&text) {
            return bad(e);
        }
    }
    if !["public", "private"].contains(&m.reach.as_str()) {
        return bad("reach must be public or private.");
    }
    if m.auth.is_some() && m.public.is_some() {
        return bad("use auth (true or false), not public together with auth.");
    }
    if !["none", "json", "markdown", "sqlite"].contains(&m.store.as_str()) {
        return bad("store must be none, json, markdown or sqlite.");
    }
    if m.stack == "static" {
        if m.start.is_some() || m.health.is_some() {
            return bad("static apps must not have start or health.");
        }
    } else if m.stack == "docker" {
        if m.health.as_deref().unwrap_or("").is_empty() {
            return bad("docker apps need health.");
        }
    } else if m.start.as_deref().unwrap_or("").is_empty()
        || m.health.as_deref().unwrap_or("").is_empty()
    {
        return bad("python and node apps need start and health.");
    }
    if let Some(h) = &m.health {
        if !h.starts_with('/') {
            return bad("health must be a path starting with /.");
        }
        // it becomes the address the server asks after the start: a value that is no address path (a space,
        // a control character) is refused here, not when the new version already runs
        if health_uri(1, h).is_none() {
            return bad("health must be a plain path like /health, without spaces.");
        }
    }
    Ok(())
}

/// The node install step: `npm ci` only with a lockfile (it refuses without one), else `npm install`.
fn node_install(dir: &FsPath) -> &'static str {
    if dir.join("package-lock.json").is_file() || dir.join("npm-shrinkwrap.json").is_file() {
        "npm ci --omit=dev"
    } else {
        "npm install --omit=dev --no-audit --no-fund"
    }
}

/// Scratch data folder of the build/test steps of one deploy: next to the version folders, made by the
/// server, never inside the code the build can write to.
fn step_dir(st: &State, name: &str, vroot: &FsPath) -> PathBuf {
    let v = vroot
        .file_name()
        .map(|f| f.to_string_lossy().into_owned())
        .unwrap_or_default();
    st.cfg.app_root(name).join(format!(".step-{v}"))
}

/// Deletes a folder with the server's own rights. False: something is left that only the app's uid may delete.
fn rm_own(p: &FsPath) -> bool {
    // a link planted by app code is only unlinked, never followed; folders outside our roots are skipped
    if std::fs::symlink_metadata(p).is_ok_and(|m| m.file_type().is_symlink()) {
        let _ = std::fs::remove_file(p);
        return true;
    }
    if !p.exists() || !crate::runner::guard_dir(p) {
        return true;
    }
    std::fs::remove_dir_all(p).is_ok()
}

/// Deletes a folder; in container mode, when the server may not delete all of it, the app's uid frees it first.
pub(crate) async fn rm_tree(p: &FsPath) {
    if !rm_own(p) && container_mode() {
        crate::runner::make_deletable(p).await;
        let _ = std::fs::remove_dir_all(p);
    }
}

/// Version folders (`v<8>`, `.step-v<8>`) under the apps folder that no app row names (ORCH-5032). An app's data
/// folder and anything else is never listed. A database that cannot be read lists nothing; an app whose row names a
/// folder that is not there is left alone, and so is one with data but no row (it was live once: an older database).
pub(crate) fn leftover_folders(st: &State) -> Vec<PathBuf> {
    let Ok(rows) = db::all_apps(&st.db.lock().unwrap()) else {
        return Vec::new();
    };
    let version = |n: &str| {
        n.strip_prefix('v').is_some_and(|id| {
            id.len() == 8
                && id
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
        })
    };
    let mut out = Vec::new();
    let Ok(apps) = std::fs::read_dir(&st.cfg.apps_dir) else {
        return out;
    };
    for app in apps.flatten() {
        // of the entry itself: a link is never followed
        if !app.file_type().is_ok_and(|t| t.is_dir()) {
            continue;
        }
        let root = app.path();
        let live = match rows.iter().find(|r| app.file_name() == r.name.as_str()) {
            Some(r) => match version_root(&root, FsPath::new(&r.code_dir)) {
                Some(v) if v.is_dir() => Some(v),
                _ => {
                    tracing::warn!(app = %r.name, "its code folder is not where the database says; left as it is");
                    continue;
                }
            },
            // the data folder is made when a deploy goes live: with no row, this database is older than the app
            None if root.join("data").exists() => {
                tracing::warn!(app = ?app.file_name(), "an app with data that the database does not know; left as it is");
                continue;
            }
            None => None,
        };
        let Ok(entries) = std::fs::read_dir(&root) else {
            continue;
        };
        for e in entries.flatten() {
            let name = e.file_name().to_string_lossy().into_owned();
            let left = version(name.strip_prefix(".step-").unwrap_or(&name));
            if left && e.file_type().is_ok_and(|t| t.is_dir()) && live.as_ref() != Some(&e.path()) {
                out.push(e.path());
            }
        }
    }
    out
}

/// Version folder name of the code in `code_dir` (images are tagged `orch-app-<name>:<vdir>-<random>`).
fn vdir_of(st: &State, name: &str, code_dir: &FsPath) -> Option<String> {
    let v = version_root(&st.cfg.app_root(name), code_dir)?;
    Some(v.file_name()?.to_string_lossy().into_owned())
}

/// Unpacks the .tar.gz into `dir`; returns the folder that holds app.toml.
fn extract(bytes: &[u8], dir: &FsPath) -> ApiResult<PathBuf> {
    std::fs::create_dir_all(dir)?;
    let gz = flate2::read::GzDecoder::new(bytes);
    let mut ar = tar::Archive::new(gz);
    let (mut total, mut count) = (0u64, 0u32);
    let bad = || ApiError::invalid("The bundle is not a valid .tar.gz.");
    for e in ar.entries().map_err(|_| bad())? {
        let mut e = e.map_err(|_| bad())?;
        let t = e.header().entry_type();
        if t.is_symlink() || t.is_hard_link() {
            return Err(ApiError::invalid("The bundle must not contain links."));
        }
        total += e.size();
        count += 1;
        if total > 500 * 1024 * 1024 || count > 50_000 {
            return Err(ApiError::too_large("The unpacked bundle is too large."));
        }
        if !e.unpack_in(dir).map_err(|_| bad())? {
            return Err(ApiError::invalid("The bundle has an unsafe path."));
        }
    }
    if crate::runner::sandboxed() || container_mode() {
        crate::runner::prep_perms(dir);
    }
    if dir.join("app.toml").is_file() {
        return Ok(dir.to_path_buf());
    }
    let subs: Vec<_> = std::fs::read_dir(dir)?
        .filter_map(|e| e.ok())
        .filter(|e| e.path().is_dir())
        .collect();
    if subs.len() == 1 && subs[0].path().join("app.toml").is_file() {
        return Ok(subs[0].path());
    }
    Err(ApiError::invalid(
        "The bundle has no app.toml at its top level.",
    ))
}

/// First path component below the app root = the version folder to delete.
fn version_root(root: &FsPath, code_dir: &FsPath) -> Option<PathBuf> {
    let rel = code_dir.strip_prefix(root).ok()?;
    Some(root.join(rel.components().next()?.as_os_str()))
}

fn choose_port(st: &State) -> ApiResult<u16> {
    let mut used = st.runner.used_ports();
    used.extend(st.sleep.reserved_ports.lock().unwrap().iter());
    for a in db::all_apps(&st.db.lock().unwrap())? {
        used.insert(a.port);
    }
    (st.cfg.port_lo..=st.cfg.port_hi)
        .find(|p| !used.contains(p) && std::net::TcpListener::bind(("127.0.0.1", *p)).is_ok())
        .ok_or_else(|| ApiError::internal("no free app port"))
}

/// The lock of one app name: a deploy holds it from start to end, a delete takes it before the global
/// `app_lock` (always in this order), the hourly sweep skips an app whose lock is taken.
/// The map entry goes when its last user drops the returned handle (ORCH-4008: a deploy of every
/// random name no longer grows the map until restart).
pub fn name_lock(st: &State, name: &str) -> NameLock {
    let lock = st
        .app_names
        .lock()
        .unwrap()
        .entry(name.to_string())
        .or_default()
        .clone();
    NameLock {
        st: st.clone(),
        name: name.to_string(),
        lock: Some(lock),
    }
}

/// A handle on one app name's lock (see `name_lock`); `lock()` / `try_lock()` through Deref.
pub struct NameLock {
    st: State,
    name: String,
    lock: Option<std::sync::Arc<tokio::sync::Mutex<()>>>,
}

impl std::ops::Deref for NameLock {
    type Target = tokio::sync::Mutex<()>;
    fn deref(&self) -> &Self::Target {
        self.lock.as_ref().expect("name lock")
    }
}

impl Drop for NameLock {
    fn drop(&mut self) {
        // every clone and every drop of a handle happens under the map lock, so the count is exact here
        let mut m = self.st.app_names.lock().unwrap();
        if let Some(l) = self.lock.take() {
            // 2 = the map's own and this one: nobody else holds or waits for the name
            if std::sync::Arc::strong_count(&l) == 2
                && m.get(&self.name)
                    .is_some_and(|e| std::sync::Arc::ptr_eq(e, &l))
            {
                m.remove(&self.name);
            }
            drop(l);
        }
    }
}

/// ORCH-4841: in the systemd sandbox apps share the server's own network, so an app can open every other app's
/// port without its link. That mode therefore runs the apps of one workspace only. `true` = `workspace` may not
/// get the apps right, because another workspace has it, still has apps, or has a deploy running (its build
/// steps go on after the right was turned off).
pub fn apps_taken(st: &State, c: &rusqlite::Connection, workspace: &str) -> ApiResult<bool> {
    Ok(crate::runner::sandboxed()
        && (db::app_workspaces(c)?.iter().any(|id| id != workspace)
            || st.deploys.lock().unwrap().iter().any(|id| id != workspace)))
}

/// The same rule where app code starts, for a server that already has several such workspaces (from an older
/// version or another sandbox mode): only the first of `app_workspaces` runs apps.
fn one_workspace(c: &rusqlite::Connection, workspace: &str) -> ApiResult<()> {
    if crate::runner::sandboxed()
        && db::app_workspaces(c)?
            .first()
            .is_some_and(|id| id != workspace)
    {
        return Err(ApiError::forbidden(ONE_WORKSPACE));
    }
    Ok(())
}

/// The same rule for an app that the admin hands to `dest` (ORCH-5603). A workspace that may start apps may
/// also get one. Any other workspace may get the last app there is: afterwards it is the only one with apps.
/// One of several stays refused, and so does a move while another workspace's deploy is still running (its
/// app would land beside the moved one).
fn one_workspace_after_move(st: &State, app: &str, dest: &str) -> ApiResult<()> {
    let c = st.db.lock().unwrap();
    if one_workspace(&c, dest).is_ok() {
        return Ok(());
    }
    let others: bool = c.query_row(
        "SELECT EXISTS(SELECT 1 FROM apps WHERE stack!='static' AND workspace!=?1 AND name!=?2)",
        [dest, app],
        |r| r.get(0),
    )?;
    if others {
        return Err(ApiError::forbidden(ONE_WORKSPACE));
    }
    if st.deploys.lock().unwrap().iter().any(|id| id != dest) {
        return Err(ApiError::conflict(
            "Another workspace's deploy is still running. Try again when it is done.",
        ));
    }
    Ok(())
}
const ONE_WORKSPACE: &str = "This server runs apps for one workspace only, and another workspace has them. Ask the person who runs the server.";

/// The workspace's app count (ORCH-4008): a new app name past `workspace_max_apps` is refused. Checked
/// before the bundle is read and again in the deploy under the app lock.
pub fn app_quota(st: &State, w: &Workspace, name: &str) -> ApiResult<()> {
    let max = st.cfg.workspace_max_apps;
    if max <= 0 {
        return Ok(());
    }
    let c = st.db.lock().unwrap();
    if db::get_app(&c, name)?.is_some_and(|a| a.workspace == w.id) {
        return Ok(());
    }
    if db::app_count(&c, &w.id)? >= max {
        return Err(ApiError::new(
            507,
            "quota_exceeded",
            format!(
                "This workspace already has {max} apps, the most it may keep. Delete one first."
            ),
        ));
    }
    Ok(())
}

/// A free app port, kept out of `choose_port` until the returned guard is dropped. Chosen under the global
/// lock (as every other `choose_port`), so two deploys never get the same port.
async fn reserve_port(st: &State) -> ApiResult<Reserved> {
    let _g = st.app_lock.lock().await;
    let p = choose_port(st)?;
    st.sleep.reserved_ports.lock().unwrap().insert(p);
    Ok(Reserved {
        st: st.clone(),
        port: Some(p),
    })
}

/// The address of an app's health check; None when `path` cannot be part of one.
fn health_uri(port: u16, path: &str) -> Option<axum::http::Uri> {
    format!("http://127.0.0.1:{port}{path}").parse().ok()
}

async fn health_ok(st: &State, port: u16, path: &str) -> bool {
    // a stored path that is no address (a row of an older server) is a failed check, never a panic
    let Some(uri) = health_uri(port, path) else {
        return false;
    };
    let Ok(req) = axum::http::Request::get(uri).body(Body::empty()) else {
        return false;
    };
    match tokio::time::timeout(Duration::from_secs(2), st.http.request(req)).await {
        Ok(Ok(r)) => r.status() == StatusCode::OK,
        _ => false,
    }
}

/// A deploy refusal: says the old version is still running only when there is one.
fn kept(msg: &str, old: bool) -> String {
    if old {
        format!("{msg} The old version is still running.")
    } else {
        msg.to_string()
    }
}

/// Why a start failed: `ended` = the process stopped by itself before it answered (else it ran but
/// never answered in time); `log` = the tail of its log, led by a plain line when it ended.
struct StartFail {
    ended: bool,
    log: String,
}

impl From<&str> for StartFail {
    fn from(log: &str) -> Self {
        StartFail {
            ended: false,
            log: log.into(),
        }
    }
}

/// Starts the process under `key` and waits for the health check. Returns the app's own variables it started with.
async fn start_and_check(
    st: &State,
    key: &str,
    name: &str,
    dir: &FsPath,
    m: &Manifest,
    port: u16,
    poll_ms: u64,
) -> Result<Vec<(String, String)>, StartFail> {
    let image = if m.stack == "docker" {
        let v = vdir_of(st, name, dir).ok_or("no version folder")?;
        Some(
            crate::runner::ensure_image(name, &v, dir, st.cfg.build_secs)
                .await
                .ok_or_else(|| StartFail {
                    ended: false,
                    log: "The app's image could not be built.".into(),
                })?,
        )
    } else {
        None
    };
    let ops = db::app_ops(&st.db.lock().unwrap(), name).unwrap_or_default();
    let mut spec = Spec {
        limits: crate::runner::Limits {
            memory_mb: ops.memory_mb,
            cpu_milli: ops.cpu_milli,
        },
        stack: m.stack.clone(),
        image,
        dir: dir.to_path_buf(),
        start: m.start.clone().unwrap_or_default(),
        port,
        base_path: format!("/a/{name}"),
        data_dir: st.cfg.app_data_dir(name),
        store: m.store.clone(),
        log: st.cfg.log_path(name),
        env: Vec::new(),
        env_file: None,
    };
    spec.env = crate::appenv::for_process(&st.cfg, name).map_err(|e| StartFail {
        ended: false,
        log: e,
    })?;
    // systemd / the engine client read the values from a private file: none on a command line, and none in
    // the engine client's own environment (where a name could change its settings). ORCH-2590: the file of
    // this start only, held until this function returns (any outcome) and then removed: no plain value stays
    // on disk while the app runs
    let _env_file = if crate::runner::sandboxed() || container_mode() {
        let f = crate::appenv::write_env_file(&st.cfg, name, &spec.env, container_mode()).map_err(
            |_| StartFail {
                ended: false,
                log: "The app's variables could not be prepared.".into(),
            },
        )?;
        spec.env_file = f.as_ref().map(|f| f.path().to_path_buf());
        f
    } else {
        None
    };
    st.runner.spawn(key, &spec).await.map_err(|e| StartFail {
        ended: false,
        log: e.to_string(),
    })?;
    let started = Instant::now();
    let deadline = Instant::now() + Duration::from_secs(st.cfg.health_secs);
    let path = m.health.clone().unwrap_or_else(|| "/".into());
    let mut ended = None;
    loop {
        if !st.runner.is_alive(key) {
            ended = Some(st.runner.exit_code(key));
            break;
        }
        if health_ok(st, port, &path).await {
            return Ok(spec.env);
        }
        if Instant::now() > deadline {
            if !st.runner.is_alive(key) {
                ended = Some(st.runner.exit_code(key));
            }
            break;
        }
        tokio::time::sleep(Duration::from_millis(poll_ms)).await;
    }
    let secs = started.elapsed().as_secs();
    // what this start wrote, not the whole log: that also holds the lines of the version still running
    let output = st.runner.output(key);
    st.runner.stop(key).await;
    let log = output.map(|o| o.text()).unwrap_or_default();
    let mut out = util::tail(&log, 4000);
    if let Some(code) = &ended {
        let code = code.as_deref().unwrap_or("no exit code");
        let quiet = if log.trim().is_empty() {
            " It wrote nothing to its log."
        } else {
            ""
        };
        out =
            format!("The app stopped by itself {secs} s after it started ({code}).{quiet}\n{out}");
    }
    Err(StartFail {
        ended: ended.is_some(),
        log: out,
    })
}

/// One workspace's place in `State::deploys`, given back when its deploy task ends. Taken before the
/// bundle is read (ORCH-4008).
pub struct DeploySlot(State, String);

impl DeploySlot {
    pub fn take(st: &State, ws: &str) -> ApiResult<Self> {
        if !st.deploys.lock().unwrap().insert(ws.to_string()) {
            return Err(ApiError::new(
                429,
                "rate_limited",
                "Another app deploy of this workspace is still running. Try again when it is done.",
            ));
        }
        Ok(DeploySlot(st.clone(), ws.to_string()))
    }
}

impl Drop for DeploySlot {
    fn drop(&mut self) {
        self.0.deploys.lock().unwrap().remove(&self.1);
    }
}

/// Deploys in a task of its own: when the client goes away mid-deploy (the request future is dropped),
/// the deploy still finishes or cleans up, and the old process is always stopped (its container or unit
/// would otherwise keep running unrouted). One deploy per workspace at a time: a client that disconnects
/// and uploads again cannot pile up builds behind the app lock.
pub async fn deploy(
    st: &State,
    slot: DeploySlot,
    w: &Workspace,
    name: &str,
    bytes: Bytes,
    expires_at: Option<String>,
    new_token: bool,
) -> ApiResult<Value> {
    let (st, w, name) = (st.clone(), w.clone(), name.to_string());
    tokio::spawn(async move {
        let _slot = slot;
        deploy_now(&st, &w, &name, bytes, expires_at, new_token).await
    })
    .await
    .map_err(ApiError::internal)?
}

async fn deploy_now(
    st: &State,
    w: &Workspace,
    name: &str,
    bytes: Bytes,
    expires_at: Option<String>,
    new_token: bool,
) -> ApiResult<Value> {
    // One deploy of a name at a time. The global app lock is held only for the checks here and for the
    // switch at the end, never through extract, build, test and health check (ORCH-3797): a wake, restart
    // or delete of every other app goes on meanwhile.
    let nl = name_lock(st, name);
    let _n = nl.lock().await;
    let existing = {
        let _g = st.app_lock.lock().await;
        let existing = db::get_app(&st.db.lock().unwrap(), name)?;
        if existing.as_ref().is_some_and(|e| e.workspace != w.id) {
            return Err(ApiError::conflict("This app name is already taken."));
        }
        one_workspace(&st.db.lock().unwrap(), &w.id)?;
        if existing.is_none() {
            app_quota(st, w, name)?;
            // a new app never inherits the variables of an older app with the same name (fail closed)
            crate::appenv::remove(&st.cfg, name).map_err(|_| {
                ApiError::internal("The old variables of this name could not be cleared.")
            })?;
        }
        // from here on a stop counts against this deploy
        st.stopped.lock().unwrap().remove(name);
        existing
    };
    let root = st.cfg.app_root(name);
    let vroot = root.join(format!("v{}", util::rand_id(8)));
    let r = deploy_inner(
        st,
        w,
        name,
        bytes,
        expires_at,
        new_token,
        existing.as_ref(),
        &vroot,
    )
    .await;
    if r.is_err() {
        if container_mode() {
            if let Some(v) = vdir_of(st, name, &vroot) {
                crate::runner::remove_images(name, Some(&v)).await;
            }
        }
        st.runner.stop(&format!("{name}~new")).await;
        rm_tree(&step_dir(st, name, &vroot)).await;
        rm_tree(&vroot).await;
        if existing.is_none() {
            // a failed first deploy leaves no empty app folder behind (fails harmlessly if not empty)
            let _ = std::fs::remove_dir(&root);
        }
    }
    r
}

#[allow(clippy::too_many_arguments)]
async fn deploy_inner(
    st: &State,
    w: &Workspace,
    name: &str,
    bytes: Bytes,
    expires_at: Option<String>,
    new_token: bool,
    existing: Option<&AppRow>,
    vroot: &FsPath,
) -> ApiResult<Value> {
    let v2 = vroot.to_path_buf();
    let dir = tokio::task::spawn_blocking(move || extract(&bytes, &v2))
        .await
        .map_err(ApiError::internal)??;
    let m = parse_manifest(&dir)?;
    if m.name != name {
        return Err(ApiError::invalid(
            "The name in app.toml does not match the name in the URL.",
        ));
    }
    let auth = m.needs_auth();
    let private_reach = m.reach == "private";
    if private_reach && st.cfg.private_url.is_none() {
        return Err(ApiError::invalid(
            "This server has no private-network address.",
        ));
    }
    if !private_reach && !auth && !w.rights.public {
        return Err(ApiError::forbidden(
            "This workspace may not share apps without an access link. The publish admin can allow it.",
        ));
    }
    let base = format!("/a/{name}");
    let data_dir = st.cfg.app_data_dir(name);
    // kept through build and test: a deploy of another app picks other ports meanwhile
    let test_res = reserve_port(st).await?;
    let test_port = test_res.port.unwrap_or_default();
    // build
    let container = container_mode();
    let build = match m.stack.as_str() {
        "python" if dir.join("requirements.txt").is_file() => Some(if container {
            "python -m venv .venv && .venv/bin/pip install --no-cache-dir -r requirements.txt"
        } else {
            "uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt"
        }),
        // `npm ci` needs a lockfile; the node template (and many small apps) ship package.json only
        "node" if dir.join("package.json").is_file() => Some(node_install(&dir)),
        _ => None,
    };
    let mut image = None;
    if m.stack == "docker" {
        let v = vdir_of(st, name, &dir).ok_or_else(|| ApiError::internal("no version folder"))?;
        let tag = crate::runner::new_image_tag(name, &v);
        let (ok, out) = crate::runner::build_image(&tag, &dir, st.cfg.build_secs).await;
        image = Some(tag);
        if !ok {
            return Err(ApiError::new(
                422,
                "test_failed",
                kept("Building the app's image failed.", existing.is_some()),
            )
            .with_output(util::tail(&out, 4000)));
        }
    }
    if let Some(b) = build {
        let bd = step_dir(st, name, vroot);
        let (ok, out) = run_step(
            b,
            &dir,
            &StepCtx {
                app: name,
                stack: &m.stack,
                image: None,
                writable: true,
                port: test_port,
                base_path: &base,
                data_dir: &bd,
                store: &m.store,
                secs: st.cfg.build_secs,
            },
        )
        .await;

        if !ok {
            return Err(ApiError::new(
                422,
                "test_failed",
                kept(
                    "Installing the app's requirements failed.",
                    existing.is_some(),
                ),
            )
            .with_output(util::tail(&out, 4000)));
        }
    }
    // test
    if let Some(t) = &m.test {
        let td = step_dir(st, name, vroot);
        let ctx = StepCtx {
            app: name,
            stack: &m.stack,
            image: image.as_deref(),
            writable: false,
            port: test_port,
            base_path: &base,
            data_dir: &td,
            store: &m.store,
            secs: st.cfg.test_secs,
        };
        let (ok, out) = run_step(t, &dir, &ctx).await;
        if !ok {
            return Err(ApiError::new(
                422,
                "test_failed",
                kept("The app's test failed.", existing.is_some()),
            )
            .with_output(util::tail(&out, 4000)));
        }
    }
    rm_tree(&step_dir(st, name, vroot)).await;
    // start the new version next to the old one
    // the test port is free again (as before, the new version may get the same one)
    drop(test_res);
    let mut port = 0;
    let mut _port_res = None;
    // the variables the new version was started with (ORCH-5665): looked at again at the switch
    let mut started_env = None;
    if m.stack != "static" {
        let r = reserve_port(st).await?;
        port = r.port.unwrap_or_default();
        _port_res = Some(r);
        match start_and_check(st, &format!("{name}~new"), name, &dir, &m, port, 150).await {
            Ok(env) => started_env = Some(env),
            Err(f) => {
                let why = if f.ended && m.stack == "docker" {
                    "The app stopped by itself before it answered its health check: check that the image runs your server."
                } else if f.ended {
                    "The app stopped by itself before it answered its health check."
                } else if container_mode() {
                    "The app did not answer its health check. Does the app listen on $HOST (not 127.0.0.1)?"
                } else {
                    "The app did not answer its health check."
                };
                return Err(
                    ApiError::new(422, "health_failed", kept(why, existing.is_some()))
                        .with_output(f.log),
                );
            }
        }
    }
    // switch, under the global lock: read the row again, the app may have changed while this deploy ran
    let _g = st.app_lock.lock().await;
    let (current, ws_alive) = {
        let c = st.db.lock().unwrap();
        (
            db::get_app(&c, name)?,
            db::get_workspace(&c, &w.id)?.is_some(),
        )
    };
    if !ws_alive {
        // the workspace was deleted meanwhile (ORCH-3794): no app row for a workspace that is gone
        return Err(ApiError::unauthorized());
    }
    // again: the apps right may have gone to another workspace while this deploy ran
    one_workspace(&st.db.lock().unwrap(), &w.id)?;
    let same = match (existing, current.as_ref()) {
        (None, None) => true,
        (Some(e), Some(c)) => c.workspace == w.id && c.code_dir == e.code_dir,
        _ => false,
    };
    if !same {
        return Err(ApiError::conflict(
            "The app was changed or deleted while this deploy ran. Deploy again.",
        ));
    }
    if st.stopped.lock().unwrap().contains(name) {
        return Err(ApiError::conflict(
            "The app was stopped while this deploy ran, so it stays stopped. Deploy again to start it.",
        ));
    }
    // settings changed during the build (link, reach, expiry) are the base for the new row
    let existing = current.as_ref();
    std::fs::create_dir_all(&data_dir)?;
    let mut view_token = None;
    let mut hash = existing.and_then(|e| e.view_token_hash.clone());
    // an app that moves between the private network and the internet gets a new link
    let moved = existing.is_some_and(|e| e.reach != m.reach);
    if auth && (hash.is_none() || new_token || moved) {
        let t = util::rand_token("apv_", 16);
        hash = Some(util::sha256_hex(&t));
        view_token = Some(t);
    }
    if !auth {
        hash = None;
    }
    // the secret address of an open private-network app changes when reach or auth changes
    let cap_nonce = match existing {
        Some(e) if e.reach == m.reach && e.public == !auth => e.cap_nonce.clone(),
        _ => util::rand_token("", 16),
    };
    let row = AppRow {
        name: name.into(),
        workspace: w.id.clone(),
        about: m.about.clone(),
        stack: m.stack.clone(),
        store: m.store.clone(),
        public: !auth,
        reach: m.reach.clone(),
        health: m.health.clone().unwrap_or_default(),
        status: "running".into(),
        port,
        code_dir: dir.to_string_lossy().into(),
        view_token_hash: hash,
        expires_at: expires_at.clone(),
        updated_at: util::now(),
        cap_nonce,
    };
    // The old process leaves the table first (requests get the offline page while it stops), then the row
    // (reach, auth, token) is written, then the new process takes the name: no request is ever served
    // old content under new access, nor new content under old access.
    let old_proc = st.runner.take(name);
    let put = db::put_app(&st.db.lock().unwrap(), &row, &util::now());
    if let Err(e) = put {
        if let Some(o) = old_proc {
            st.runner.stop_taken(o).await;
        }
        return Err(e.into());
    }
    st.runner.rename(&format!("{name}~new"), name);
    st.sleep.sleeping.lock().unwrap().remove(name);
    st.sleep.cooldown.lock().unwrap().remove(name);
    touch(st, name);
    // ORCH-5665: the variables were changed while the new version started and passed its health check (that
    // change restarted the old one). The new version restarts once, still under the app lock, so it never
    // goes on with values that were replaced or removed.
    let changed = started_env.is_some_and(|e| crate::appenv::for_process(&st.cfg, name) != Ok(e));
    let restarted = if changed {
        start_existing(st, &row).await
    } else {
        Ok("running")
    };
    // the new version is live: stopping and removing the old one needs only the name lock
    drop(_g);
    if let Some(o) = old_proc {
        st.runner.stop_taken(o).await;
    }
    if let Some(old) = existing {
        let root = st.cfg.app_root(name);
        if let Some(v) = version_root(&root, FsPath::new(&old.code_dir)) {
            if v != vroot {
                if container_mode() && old.stack == "docker" {
                    if let Some(v) = vdir_of(st, name, FsPath::new(&old.code_dir)) {
                        crate::runner::remove_images(name, Some(&v)).await;
                    }
                }
                rm_tree(&v).await;
            }
        }
    }
    // an app the operator keeps awake or backs up does not expire (ORCH-5269)
    let expires_at =
        db::get_app(&st.db.lock().unwrap(), name)?.map_or(expires_at, |a| a.expires_at);
    // files of older versions in S3 go; the new version's big files move in the background (ORCH-4026)
    let _ = db::s3_drop(&st.db.lock().unwrap(), "app", name, Some(&row.code_dir));
    crate::bigfiles::nudge(st);
    // Never an error from here on: the switch happened, and an error makes the caller remove this version's
    // files. A restart that could not be saved (rare: the row was written a moment ago) left the new version
    // running as it was started; the operator's log says so.
    let status = restarted.unwrap_or_else(|e| {
        tracing::error!(app = %name, "variables changed during the deploy, but the restart was not saved: {}", e.message);
        "running"
    });
    Ok(json!({
        "name": name,
        "url": app_url(st, &m.reach, name, &w.id),
        "stable_url": stable_url(st, &row),
        "status": status,
        "expires_at": expires_at,
        "view_token": view_token,
    }))
}

/// New settings for a deployed app, no upload (PATCH /v1/apps/<name>). The row is written under the app lock with
/// the same rules as a deploy: a new private link when one is asked for, when the link is turned on, or when the
/// app moves between the private network and the internet; a new secret address when reach or auth changes.
/// Access is read from the row on every request, so the change holds from the next request on.
pub async fn settings(
    st: &State,
    w: &Workspace,
    name: &str,
    reach: Option<String>,
    needs_link: Option<bool>,
    new_token: bool,
    expires_at: Option<Option<String>>,
) -> ApiResult<Value> {
    let _g = st.app_lock.lock().await;
    let e = match db::get_app(&st.db.lock().unwrap(), name)? {
        Some(a) if a.workspace == w.id => a,
        _ => return Err(ApiError::not_found("No such app.")),
    };
    let reach = reach.unwrap_or_else(|| e.reach.clone());
    let auth = needs_link.unwrap_or(!e.public);
    if reach == "private" && st.cfg.private_url.is_none() {
        return Err(ApiError::invalid(
            "This server has no private-network address.",
        ));
    }
    if reach != "private" && !auth && !w.rights.public {
        return Err(ApiError::forbidden(
            "This workspace may not share apps without an access link. The publish admin can allow it.",
        ));
    }
    if new_token && !auth {
        return Err(ApiError::invalid(
            "This app opens without a private link, so it has no link to renew.",
        ));
    }
    let moved = e.reach != reach;
    let mut view_token = None;
    let mut hash = e.view_token_hash.clone().filter(|h| !h.is_empty());
    if auth && (hash.is_none() || new_token || moved) {
        let t = util::rand_token("apv_", 16);
        hash = Some(util::sha256_hex(&t));
        view_token = Some(t);
    }
    if !auth {
        hash = None;
    }
    let cap_nonce = if e.reach == reach && e.public == !auth {
        e.cap_nonce.clone()
    } else {
        util::rand_token("", 16)
    };
    let row = AppRow {
        public: !auth,
        reach,
        view_token_hash: hash,
        cap_nonce,
        expires_at: expires_at.unwrap_or_else(|| e.expires_at.clone()),
        updated_at: util::now(),
        ..e
    };
    db::put_app(&st.db.lock().unwrap(), &row, &util::now())?;
    let mut out = app_json(st, &row);
    out["view_token"] = json!(view_token);
    Ok(out)
}

pub fn status_of(st: &State, a: &AppRow) -> &'static str {
    if a.status == "stopped" {
        "stopped"
    } else if a.stack == "static" || st.runner.is_alive(&a.name) || is_sleeping(st, &a.name) {
        "running"
    } else {
        "failed"
    }
}

/// Stopped for idleness: the app is available, it starts on the next request.
pub fn is_sleeping(st: &State, name: &str) -> bool {
    st.sleep.sleeping.lock().unwrap().contains(name)
}

/// Static apps are always awake; others while their process runs.
fn is_awake(st: &State, a: &AppRow) -> bool {
    a.status != "stopped" && (a.stack == "static" || st.runner.is_alive(&a.name))
}

/// The address of an app on the listener it is served on (its own host name when the operator gave it one).
fn app_url(st: &State, reach: &str, name: &str, workspace: &str) -> String {
    if reach == "public" || (reach == "private" && st.cfg.private_url.is_some()) {
        if let Some(h) = st.cfg.host_of(name, workspace) {
            return format!("{}://{h}", host_scheme(st));
        }
    }
    let base = match (reach, &st.cfg.private_url) {
        ("private", Some(u)) => u,
        _ => &st.cfg.public_url,
    };
    format!("{base}/a/{name}")
}

/// ORCH-2638: the stable `~<cap>` address of an open private-network app, where its pages, phones and scripts
/// reach it directly (the plain address only redirects a GET there). Other apps have none.
fn stable_url(st: &State, a: &AppRow) -> Option<String> {
    if !(a.public && a.reach == "private") {
        return None;
    }
    let base = st.cfg.private_url.as_ref()?;
    // on its own private host name (ORCH-4443) the app has its own origin: that address is the stable one
    if let Some(h) = st.cfg.host_of(&a.name, &a.workspace) {
        return Some(format!("{}://{h}/", host_scheme(st)));
    }
    Some(format!("{base}/a/{}/~{}/", a.name, app_cap(st, a)?))
}

pub fn app_json(st: &State, a: &AppRow) -> Value {
    let mut v = json!({
        "name": a.name, "stack": a.stack, "store": a.store, "public": a.public,
        "reach": a.reach, "auth": !a.public,
        "status": status_of(st, a), "awake": is_awake(st, a), "url": app_url(st, &a.reach, &a.name, &a.workspace),
        "stable_url": stable_url(st, a),
        "domain": crate::domains::of_app(st, a),
        "expires_at": a.expires_at, "updated_at": a.updated_at,
    });
    v["ops"] = crate::backup::ops_json(st, &a.name, &a.workspace);
    // what is on the publish disk and what is in S3, only while big files go to S3 (ORCH-4026)
    if let Some(s) = crate::bigfiles::app_storage(st, a) {
        v["storage"] = s;
    }
    v
}

/// The app's own variables (ORCH-2484): names and set times only, never values.
pub fn env_names(st: &State, name: &str) -> ApiResult<Value> {
    let v = crate::appenv::load(&st.cfg, name).map_err(env_unreadable)?;
    Ok(json!({"name": name, "vars": crate::appenv::names(&v)}))
}

/// The variables of an app cannot be opened (no key, another key, a broken file): the plain sentence, no value.
fn env_unreadable(e: String) -> ApiError {
    tracing::error!("app variables of an app cannot be read: {e}");
    ApiError::new(500, "env_unreadable", e)
}

/// Sets and removes variables in one go (all or nothing), then restarts a running app so it sees them.
/// The answer and every refusal name variables at most, never a value.
pub async fn env_change(
    st: &State,
    w: &Workspace,
    name: &str,
    set: &std::collections::BTreeMap<String, String>,
    unset: &[String],
    replace: bool,
) -> ApiResult<Value> {
    let _g = st.app_lock.lock().await;
    // checked again under the lock: the app may have been deleted and re-made by another workspace
    let a = db::get_app(&st.db.lock().unwrap(), name)?
        .filter(|a| a.workspace == w.id)
        .ok_or_else(|| ApiError::not_found("No such app."))?;
    // a file that cannot be opened any more (lost key) is only ever replaced as a whole, never merged into
    let mut v = match crate::appenv::load(&st.cfg, name) {
        Ok(v) => v,
        Err(_) if replace => crate::appenv::Vars::default(),
        Err(e) => return Err(env_unreadable(e)),
    };
    crate::appenv::change(&mut v, set, unset, replace, &util::now()).map_err(ApiError::invalid)?;
    crate::appenv::save(&st.cfg, name, &v)
        .map_err(|_| ApiError::internal("The variables could not be saved."))?;
    let status = if a.status == "running" {
        start_existing(st, &a).await.map_err(|e| ApiError {
            message: "The variables are saved, but the app still runs with the old ones. Restart the app in a few minutes.".into(),
            ..e
        })?
    } else {
        "stopped"
    };
    Ok(json!({"name": name, "vars": crate::appenv::names(&v), "status": status}))
}

/// (re)starts the stored version of an app. Caller holds app_lock. The row is saved before anything is stopped
/// or started (ORCH-5028): when that fails, the app stays as it was and the caller hears it.
pub(crate) async fn start_existing(st: &State, a: &AppRow) -> ApiResult<&'static str> {
    let docker_off = a.stack == "docker" && !crate::runner::docker_apps_enabled();
    let dir = PathBuf::from(&a.code_dir);
    let mut row = a.clone();
    row.status = "running".into();
    row.updated_at = util::now();
    // read before the row is saved: an app the sandbox may not run for this workspace gets no new port
    let allowed = if a.stack == "static" || docker_off {
        Ok(())
    } else {
        one_workspace(&st.db.lock().unwrap(), &a.workspace)
    };
    let start = if a.stack == "static" || docker_off || allowed.is_err() {
        None
    } else {
        match (parse_manifest(&dir), choose_port(st)) {
            (Ok(m), Ok(port)) => {
                row.port = port;
                Some((m, port))
            }
            _ => None,
        }
    };
    let put = db::put_app(&st.db.lock().unwrap(), &row, &util::now());
    put.map_err(|e| {
        ApiError::not_saved(
            e,
            "The restart could not be saved, so the app is as it was. Try again in a few minutes.",
        )
    })?;
    st.stopped.lock().unwrap().remove(&a.name);
    st.runner.stop(&a.name).await;
    st.sleep.sleeping.lock().unwrap().remove(&a.name);
    st.sleep.cooldown.lock().unwrap().remove(&a.name);
    touch(st, &a.name);
    if docker_off {
        // keep the reason where the owner looks: the app's log
        crate::runner::append_log(
            &st.cfg.log_path(&a.name),
            b"This server doesn't run apps with their own Dockerfile.\n",
        );
        return Ok("failed");
    }
    if a.stack == "static" {
        return Ok("running");
    }
    if let Err(e) = allowed {
        tracing::warn!(app = %a.name, workspace = %a.workspace, "app not started: the systemd sandbox runs apps for one workspace only");
        crate::runner::append_log(
            &st.cfg.log_path(&a.name),
            format!("{}\n", e.message).as_bytes(),
        );
        return Ok("failed");
    }
    let Some((m, port)) = start else {
        return Ok("failed");
    };
    let started = start_and_check(st, &a.name, &a.name, &dir, &m, port, 150).await;
    Ok(if started.is_ok() { "running" } else { "failed" })
}

/// The app under the lock, and (for a workspace's own call) still owned by it: a move or a delete may have
/// happened while the caller waited for the lock.
fn locked_app(st: &State, name: &str, owner: Option<&str>) -> ApiResult<AppRow> {
    db::get_app(&st.db.lock().unwrap(), name)?
        .filter(|a| owner.is_none_or(|o| a.workspace == o))
        .ok_or_else(|| ApiError::not_found("No such app."))
}

/// `owner`: the calling workspace (checked under the lock); `None` for the admin.
pub async fn restart(st: &State, name: &str, owner: Option<&str>) -> ApiResult<Value> {
    let _g = st.app_lock.lock().await;
    let a = locked_app(st, name, owner)?;
    let status = start_existing(st, &a).await?;
    Ok(json!({"name": name, "status": status}))
}

/// Ends the app's process, awake or asleep. Caller holds app_lock and writes the row.
pub(crate) async fn halt(st: &State, name: &str) {
    st.runner.stop(name).await;
    st.runner.stop(&format!("{name}~wake")).await;
    st.sleep.sleeping.lock().unwrap().remove(name);
}

/// The lock of one app's wake (see `wake`), taken before `app_lock`: no start on a request while it is held.
pub(crate) fn wake_lock(st: &State, name: &str) -> std::sync::Arc<tokio::sync::Mutex<()>> {
    st.sleep
        .wake
        .lock()
        .unwrap()
        .entry(name.to_string())
        .or_default()
        .clone()
}

pub async fn stop(st: &State, name: &str, owner: Option<&str>) -> ApiResult<Value> {
    let _g = st.app_lock.lock().await;
    let mut a = locked_app(st, name, owner)?;
    a.status = "stopped".into();
    let put = db::put_app(&st.db.lock().unwrap(), &a, &util::now());
    put.map_err(|e| {
        ApiError::not_saved(
            e,
            "The app could not be stopped and still runs. Try again in a few minutes.",
        )
    })?;
    st.stopped.lock().unwrap().insert(name.to_string());
    halt(st, name).await;
    Ok(json!({"name": name, "status": "stopped"}))
}

/// The folder of an app being deleted: `.gone-<app name>-<random>` in the apps folder.
const GONE: &str = ".gone-";

/// Finishes deletes a crash cut off (ORCH-5028): the folder set aside goes when the app's row is gone too, and goes
/// back when the row is still there without a folder. Runs at start and in the hourly sweep.
pub async fn finish_deletes(st: &State) {
    let _g = st.app_lock.lock().await;
    let Ok(rd) = std::fs::read_dir(&st.cfg.apps_dir) else {
        return tracing::error!("the apps folder cannot be read");
    };
    for e in rd.flatten() {
        let file = e.file_name().to_string_lossy().into_owned();
        let Some((name, _)) = file.strip_prefix(GONE).and_then(|r| r.rsplit_once('-')) else {
            continue;
        };
        let row = db::get_app(&st.db.lock().unwrap(), name);
        let Some(row) = db::read_or_log("the app of a deleted folder", row) else {
            return;
        };
        let root = st.cfg.app_root(name);
        if row.is_some() && !root.exists() {
            if let Err(e) = std::fs::rename(e.path(), &root) {
                tracing::error!(app = %name, "the app's folder could not be put back: {e}");
            }
        } else {
            rm_tree(&e.path()).await;
        }
    }
}

/// Stops and deletes an app with its code and data. Caller holds app_lock. When the delete cannot be saved, the app
/// stays as it was, running and with its files, and the caller hears it (ORCH-5028).
pub async fn remove(st: &State, name: &str) -> ApiResult<()> {
    // the name feeds a path: only the plain charset (routes also look the app up first)
    if name.is_empty()
        || !name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
    {
        return Ok(());
    }
    // the row, its files in S3 and the names of its folder and variables go in one step (the big-files mover
    // checks the row under the same lock). Folder and variables are set aside before the row is gone: the next app
    // of this name, maybe another workspace's, never finds them, whatever fails after this.
    let root = st.cfg.app_root(name);
    let aside = st
        .cfg
        .apps_dir
        .join(format!("{GONE}{name}-{}", util::rand_id(8)));
    let mut moved: Vec<(PathBuf, PathBuf)> = Vec::new();
    let mut delete = || -> ApiResult<usize> {
        let c = st.db.lock().unwrap();
        let tx = c.unchecked_transaction()?;
        db::delete_app(&tx, name)?;
        let queued = db::s3_drop(&tx, "app", name, None)?;
        match std::fs::rename(&root, &aside) {
            Ok(()) => moved.push((root.clone(), aside.clone())),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(e.into()),
        }
        moved.extend(crate::appenv::set_aside(&st.cfg, name)?);
        tx.commit()?;
        Ok(queued)
    };
    let deleted = delete();
    let queued = deleted.map_err(|e| {
        for (from, to) in &moved {
            if let Err(e) = std::fs::rename(to, from) {
                tracing::error!(app = %name, "{} could not be put back to {}: {e}", to.display(), from.display());
            }
        }
        ApiError {
            message: "The app could not be deleted and is still there. Try again in a few minutes."
                .into(),
            ..e
        }
    })?;
    for (_, to) in moved.iter().filter(|(from, _)| *from != root) {
        let _ = std::fs::remove_file(to);
    }
    st.runner.stop(name).await;
    // a wake under way: its process must not outlive the app
    st.runner.stop(&format!("{name}~wake")).await;
    st.stopped.lock().unwrap().remove(name);
    st.sleep.sleeping.lock().unwrap().remove(name);
    st.sleep.activity.lock().unwrap().remove(name);
    st.sleep.cooldown.lock().unwrap().remove(name);
    st.sleep.wake.lock().unwrap().remove(name);
    st.care.starts.lock().unwrap().remove(name);
    st.care.ended.lock().unwrap().remove(name);
    if container_mode() {
        crate::runner::remove_images(name, None).await;
    }
    // the app is gone: the caller never waits for the helper container, which may have to fetch its image first
    // (#5703). A restart in between: finish_deletes removes the folder.
    if !rm_own(&aside) {
        tokio::spawn(async move { rm_tree(&aside).await });
    }
    let _ = std::fs::remove_file(st.cfg.log_path(name));
    let _ = crate::appenv::remove(&st.cfg, name);
    if queued > 0 {
        crate::bigfiles::nudge(st);
    }
    Ok(())
}

/// Hands an app to another workspace (admin only, ORCH-2844). Its name, code, data and variables stay where
/// they are: all of them are keyed by the app's name, not its workspace. What the old workspace held stops:
/// the private view link (the new workspace makes a new one) and the open private-network address (a new cap).
/// An operator host name (ORCH_PUBLISH_APP_HOSTS) names the workspace, so the answer gives the exact line
/// to change; until then the host answers nothing. `apply = false` only says what would happen.
pub async fn move_to(st: &State, name: &str, to: &str, apply: bool) -> ApiResult<Value> {
    let _g = if apply {
        Some(st.app_lock.lock().await)
    } else {
        None
    };
    let (a, from, dest) = {
        let c = st.db.lock().unwrap();
        let a = db::get_app(&c, name)?.ok_or_else(|| ApiError::not_found("No such app."))?;
        let dest = db::get_workspace(&c, to)?
            .ok_or_else(|| ApiError::not_found("No such workspace to move the app to."))?;
        let from = db::get_workspace(&c, &a.workspace)?;
        (a, from, dest)
    };
    if a.workspace == dest.id {
        return Err(ApiError::conflict(
            "The app already belongs to that workspace.",
        ));
    }
    if !dest.rights.apps {
        return Err(ApiError::forbidden(
            "That workspace may not have apps. Give it the apps right first.",
        ));
    }
    // one more app for the new workspace: the same limit as a deploy (ORCH-5603)
    app_quota(st, &dest, &a.name)?;
    // a moved app is not restarted: refuse here what a start would refuse once it is there
    if a.stack != "static" {
        one_workspace_after_move(st, &a.name, &dest.id)?;
    }
    // the same rule as a deploy: an app open to everyone on the internet needs the public right
    if a.reach != "private" && a.public && !dest.rights.public {
        return Err(ApiError::forbidden(
            "That workspace may not share apps without an access link. Give it that right first.",
        ));
    }
    let hosts: Vec<Value> = st
        .cfg
        .app_hosts
        .iter()
        .filter(|h| h.app == a.name)
        .map(|h| {
            json!({
                "host": h.host,
                "line_now": format!("{}={}@{}", h.host, h.app, h.workspace),
                "line_after": format!("{}={}@{}", h.host, h.app, dest.id),
                "ready": h.workspace == dest.id,
            })
        })
        .collect();
    // the domain the old workspace set goes with the move: the new one adds its own
    let domain = db::domain_of(&st.db.lock().unwrap(), &a.name)?.map(|d| d.host);
    let link_reset = !a.public && a.view_token_hash.as_deref().is_some_and(|h| !h.is_empty());
    let open_address_reset = a.public && a.reach == "private";
    let out = json!({
        "name": a.name,
        "from": a.workspace,
        "from_name": from.map(|w| w.name).unwrap_or_default(),
        "to": dest.id,
        "to_name": dest.name,
        "dry_run": !apply,
        "keeps": ["name", "code", "data", "variables", "reach", "expiry"],
        "link_reset": link_reset,
        "open_address_reset": open_address_reset,
        "hosts": hosts,
        "domain_removed": domain,
    });
    if !apply {
        return Ok(out);
    }
    let row = AppRow {
        workspace: dest.id.clone(),
        // the old workspace's private link stops; the new one asks for a new link
        view_token_hash: None,
        cap_nonce: util::rand_token("", 16),
        updated_at: util::now(),
        ..a.clone()
    };
    {
        let c = st.db.lock().unwrap();
        db::put_app(&c, &row, &util::now())?;
        db::delete_domain_of(&c, &a.name)?;
        // its backups go with the app (ORCH-5269); those of an earlier owner of the name do not
        c.execute(
            "UPDATE app_backups SET workspace=?3 WHERE app=?1 AND workspace=?2",
            [&a.name, &a.workspace, &dest.id],
        )?;
    }
    tracing::info!(app = %a.name, from = %a.workspace, to = %dest.id, "app moved to another workspace (admin)");
    Ok(out)
}

/// Container mode, before the listeners start: removes leftover step containers and containers of
/// apps that are not in the database (this instance only).
pub async fn startup_sweep(st: &State) {
    if container_mode() {
        let apps = db::all_apps(&st.db.lock().unwrap());
        // not read is not "no apps": then nothing is removed
        let Some(apps) = db::read_or_log("the apps at start", apps) else {
            return;
        };
        let known = apps.iter().map(|a| a.name.clone()).collect();
        crate::runner::sweep_containers(&known).await;
    }
}

pub async fn resume_all(st: &State) {
    let apps = db::all_apps(&st.db.lock().unwrap());
    let apps = db::read_or_log("the apps to start again", apps).unwrap_or_default();
    for a in apps
        .into_iter()
        .filter(|a| a.status == "running" && a.stack != "static")
    {
        let _g = st.app_lock.lock().await;
        // read again under the lock: stopped, deleted, redeployed or restarted while the apps before it started
        let found = db::get_app(&st.db.lock().unwrap(), &a.name);
        let a = match found {
            Ok(Some(a)) if a.status == "running" && a.stack != "static" => a,
            _ => continue,
        };
        if st.runner.is_alive(&a.name) {
            continue;
        }
        if st.cfg.idle_secs > 0 && (a.stack != "docker" || crate::runner::docker_apps_enabled()) {
            // scale to zero: apps start on their first request (saves memory after a restart)
            st.sleep.sleeping.lock().unwrap().insert(a.name.clone());
            continue;
        }
        if let Err(e) = start_existing(st, &a).await {
            tracing::error!(app = %a.name, "app not started again: {}", e.message);
        }
    }
}

// ---- public /a/<name>/...

fn text(status: u16, body: &str) -> Response {
    (
        StatusCode::from_u16(status).unwrap(),
        [(header::CONTENT_TYPE, "text/plain; charset=utf-8")],
        body.to_string(),
    )
        .into_response()
}

fn private_page() -> Response {
    crate::web::notice(
        401,
        "lock",
        "This app is private",
        "Ask the owner for a new link.",
        false,
    )
}

fn paused_page() -> Response {
    crate::web::notice(
        503,
        "offline",
        "This app is paused",
        "The owner stopped it for now. Ask the owner to start it again.",
        false,
    )
}

fn offline_page() -> Response {
    crate::web::notice(
        503,
        "offline",
        "This app is offline",
        "It is not running right now. Try again in a moment, or ask the owner to start it.",
        true,
    )
}

/// An app answers only on the listener it belongs to; on the other one it counts as missing.
fn visible(app: Option<AppRow>, req: &Request) -> Option<AppRow> {
    let l = req
        .extensions()
        .get::<crate::Listener>()
        .copied()
        .unwrap_or(crate::Listener::Public);
    app.filter(|a| (a.reach == "private") == (l == crate::Listener::Private))
}

/// URL of the listener the request came in on.
fn listener_url<'a>(st: &'a State, req: &Request) -> &'a str {
    match (
        req.extensions().get::<crate::Listener>(),
        &st.cfg.private_url,
    ) {
        (Some(crate::Listener::Private), Some(u)) => u,
        _ => &st.cfg.public_url,
    }
}

pub async fn serve_root(St(st): St<State>, Path(name): Path<String>, req: Request) -> Response {
    handle(st, name, String::new(), req).await
}

pub async fn serve(
    St(st): St<State>,
    Path((name, rest)): Path<(String, String)>,
    req: Request,
) -> Response {
    handle(st, name, rest, req).await
}

fn cookie_name(name: &str) -> String {
    format!("orch_app_{name}")
}

/// Every value of a cookie name, in the order the browser sent them (a longer-path cookie comes first, so a
/// cookie another page of the same site tossed in can stand before the real one, ORCH-4214).
fn cookie_values(req: &Request, cname: &str) -> Vec<String> {
    let mut out = Vec::new();
    for h in req.headers().get_all(header::COOKIE) {
        for part in h.to_str().unwrap_or("").split(';') {
            if let Some((k, v)) = part.trim().split_once('=') {
                if k == cname {
                    out.push(v.to_string());
                }
            }
        }
    }
    out
}

/// Every response under /a/<name>/ is sandboxed: the page gets an opaque origin, so one app's
/// script can never read another app's pages (all apps share one origin). Never add
/// `allow-same-origin` or `allow-top-navigation`; there is deliberately no opt-out here. An app with its own
/// host name (ORCH-2646, operator only) has its own origin and is served by `serve_host` without it.
const APP_CSP: &str = "sandbox allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox allow-modals allow-downloads";

/// Not expired and not paused: only then does any CORS answer or capability count.
fn is_live(a: &AppRow) -> bool {
    a.status != "stopped"
        && !a
            .expires_at
            .as_deref()
            .is_some_and(|e| e <= util::now().as_str())
}

/// Set-Cookie headers an app may set: own cookies only, host-only, scoped under /a/<name>/.
/// Anything that could touch orch's cookies or another app's path is dropped.
fn cookie_allowed(v: &str, name: &str) -> bool {
    let mut parts = v.split(';');
    let first = parts.next().unwrap_or("");
    let cname = first
        .split('=')
        .next()
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    if cname.starts_with("orch_") || cname.starts_with("__host-") || cname.starts_with("__secure-")
    {
        return false;
    }
    let mut path_ok = false;
    for attr in parts {
        let (k, val) = attr.split_once('=').unwrap_or((attr, ""));
        match k.trim().to_ascii_lowercase().as_str() {
            "domain" => return false,
            "path" => {
                let val = val.trim();
                let base = format!("/a/{name}");
                path_ok =
                    !val.contains("..") && (val == base || val.starts_with(&format!("{base}/")));
            }
            _ => {}
        }
    }
    path_ok
}

fn sanitize_proxied(resp: &mut Response, app: &AppRow) {
    let h = resp.headers_mut();
    h.remove("service-worker-allowed");
    // origin-wide policies: one app must never set them for every app on this origin
    for n in [
        "clear-site-data",
        "nel",
        "report-to",
        "reporting-endpoints",
        "strict-transport-security",
        "alt-svc",
        "accept-ch",
        "critical-ch",
        "origin-agent-cluster",
    ] {
        h.remove(n);
    }
    let kept: Vec<_> = h
        .get_all(header::SET_COOKIE)
        .iter()
        .filter(|v| v.to_str().is_ok_and(|v| cookie_allowed(v, &app.name)))
        .cloned()
        .collect();
    h.remove(header::SET_COOKIE);
    for v in kept {
        h.append(header::SET_COOKIE, v);
    }
    if capped(app) {
        h.remove(header::REFRESH);
        h.remove(header::LINK);
    }
}

async fn handle(st: State, name: String, rest: String, mut req: Request) -> Response {
    if let Some(r) = moved_to_own_host(&st, &name, &req) {
        return r;
    }
    if cross_origin_cookie_write(&st, &req) {
        // no cookie reaches the app or orch's private-app check: the write goes on signed out (an app's own key
        // in Authorization stays: its script sends it, the frame cannot know it)
        req.headers_mut().remove(header::COOKIE);
    }
    let origin_null = req
        .headers()
        .get(header::ORIGIN)
        .is_some_and(|o| o.as_bytes() == b"null");
    let preflight = req.method() == axum::http::Method::OPTIONS
        && req
            .headers()
            .contains_key(header::ACCESS_CONTROL_REQUEST_METHOD);
    // Chrome's private-network check: a page asks before it calls a private address (the private
    // listener) and needs the allow header back, else the call is blocked (MGMT-69, ORCH-3325)
    let private_network = preflight
        && req
            .headers()
            .get("access-control-request-private-network")
            .is_some_and(|v| v.as_bytes().eq_ignore_ascii_case(b"true"));
    let app = visible(
        db::get_app(&st.db.lock().unwrap(), &name).ok().flatten(),
        &req,
    );
    let private = app.as_ref().is_some_and(capped);
    // CORS for the opaque-origin page: public apps (readable by anyone), and private apps only
    // for requests that carry the app's own capability (an attacker app does not know it)
    let cap_valid = app.as_ref().is_some_and(|a| {
        capped(a)
            && is_live(a)
            && split_cap(&rest)
                .is_some_and(|(c, _)| app_cap(&st, a).is_some_and(|k| util::ct_eq(c, &k)))
    });
    let public_live = app
        .as_ref()
        .is_some_and(|a| a.public && a.reach == "public" && is_live(a));
    let public = (origin_null || preflight) && (public_live || cap_valid);
    let mut resp = if preflight && public {
        // answered here, never forwarded to the app; public content is readable by anyone anyway
        let mut r = StatusCode::NO_CONTENT.into_response();
        let h = r.headers_mut();
        h.insert(
            header::ACCESS_CONTROL_ALLOW_METHODS,
            "GET, POST, PUT, PATCH, DELETE".parse().unwrap(),
        );
        // authorization: an app's own Bearer key (its sign-in), set by the page's script; the browser
        // never adds it by itself, and orch keys and Basic/Digest are dropped before the app (app_authorization)
        h.insert(
            header::ACCESS_CONTROL_ALLOW_HEADERS,
            "content-type, accept, x-requested-with, authorization"
                .parse()
                .unwrap(),
        );
        h.insert(header::ACCESS_CONTROL_MAX_AGE, "600".parse().unwrap());
        if private_network {
            h.insert(
                axum::http::HeaderName::from_static("access-control-allow-private-network"),
                axum::http::HeaderValue::from_static("true"),
            );
        }
        r
    } else {
        handle_inner(st, name, req).await
    };
    let h = resp.headers_mut();
    if public && (origin_null || preflight) {
        h.insert(header::ACCESS_CONTROL_ALLOW_ORIGIN, "null".parse().unwrap());
        h.remove(header::ACCESS_CONTROL_ALLOW_CREDENTIALS);
    }
    h.append(header::VARY, "Origin".parse().unwrap());
    if private {
        // the capability path must not leak through Referer or caches
        h.insert(header::REFERRER_POLICY, "no-referrer".parse().unwrap());
        h.insert(header::CACHE_CONTROL, "private, no-store".parse().unwrap());
    }
    h.append(header::CONTENT_SECURITY_POLICY, APP_CSP.parse().unwrap());
    resp
}

/// Capability for a private app: pages under `/a/<name>/~<cap>/` need no cookie, so the
/// sandboxed (opaque-origin) page can load its own relative CSS, JS, images and fetch() calls.
/// A new view token changes the cap.
fn app_cap(st: &State, app: &AppRow) -> Option<String> {
    if app.public {
        // open app on the private network: stable address, no view token
        return (app.reach == "private").then(|| {
            util::hmac_sha256(
                &st.app_key,
                format!("open\0{}\0{}", app.name, app.cap_nonce).as_bytes(),
            )[..16]
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect()
        });
    }
    let hash = app.view_token_hash.as_deref().filter(|h| !h.is_empty())?;
    let mut m = b"orch-publish-app-cap/1".to_vec();
    for f in [app.name.as_bytes(), hash.as_bytes()] {
        m.extend_from_slice(&(f.len() as u32).to_be_bytes());
        m.extend_from_slice(f);
    }
    Some(
        util::hmac_sha256(&st.app_key, &m)[..16]
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect(),
    )
}

/// Apps served under a secret `~<cap>` address: those with auth, and open apps on the private network
/// (so a foreign page on that network cannot read them cross-origin).
fn capped(a: &AppRow) -> bool {
    !a.public || a.reach == "private"
}

/// `~<cap>/<inner>` -> (cap, inner)
fn split_cap(rest: &str) -> Option<(&str, &str)> {
    let r = rest.strip_prefix('~')?;
    Some(r.split_once('/').unwrap_or((r, "")))
}

async fn handle_inner(st: State, name: String, req: Request) -> Response {
    let app = match visible(
        db::get_app(&st.db.lock().unwrap(), &name).ok().flatten(),
        &req,
    ) {
        Some(a) => a,
        _ => {
            return crate::web::notice(
                404,
                "link",
                "This app isn\u{2019}t available",
                "Check the link or ask the sender for a new one.",
                false,
            )
        }
    };
    let query = req.uri().query().unwrap_or("").to_string();
    // ORCH-4802: the path after /a/<name>/ as the browser sent it, not the router's decoded one: the app and a
    // redirect get `%20`, `%3F`, `%23`, `%2F` and `%C3%A9` unchanged, as on an app's own host
    let mut rest = req
        .uri()
        .path()
        .splitn(4, '/')
        .nth(3)
        .unwrap_or("")
        .to_string();
    // private apps: peel off a `~<cap>/` prefix; the backend and file lookup see the inner path
    let mut cap_ok = false;
    let mut had_cap = false;
    if capped(&app) {
        if let Some((cap, inner)) = split_cap(&rest) {
            cap_ok = app_cap(&st, &app).is_some_and(|k| util::ct_eq(cap, &k));
            had_cap = true;
            rest = inner.to_string();
        }
    }
    if had_cap && rest.is_empty() && !req.uri().path().ends_with('/') {
        // keep relative links working: /a/x/~cap -> /a/x/~cap/
        let loc = format!(
            "{}/{}",
            req.uri().path(),
            if query.is_empty() {
                String::new()
            } else {
                format!("?{query}")
            }
        );
        return (StatusCode::PERMANENT_REDIRECT, [(header::LOCATION, loc)]).into_response();
    }
    if !req.uri().path().ends_with('/') && rest.is_empty() && !had_cap {
        let loc = format!(
            "/a/{name}/{}",
            if query.is_empty() {
                String::new()
            } else {
                format!("?{query}")
            }
        );
        return (StatusCode::PERMANENT_REDIRECT, [(header::LOCATION, loc)]).into_response();
    }
    if app
        .expires_at
        .as_deref()
        .is_some_and(|e| e <= util::now().as_str())
    {
        return crate::web::notice(
            410,
            "clock",
            "This app has expired",
            "It is no longer available. Ask the owner to share it again.",
            false,
        );
    }
    if app.public && app.reach == "private" && had_cap && !cap_ok {
        // a stale or wrong secret address (e.g. before a rotation) is a missing app, not a redirect to the new one
        return notice_gone();
    }
    if app.public && app.reach == "private" && !cap_ok {
        // open app on the private network: move to its secret address (no token needed, no CORS headers)
        if req.method() != axum::http::Method::GET && req.method() != axum::http::Method::HEAD {
            return private_page();
        }
        let Some(cap) = app_cap(&st, &app) else {
            return private_page();
        };
        let loc = format!(
            "/a/{name}/~{cap}/{rest}{}",
            if query.is_empty() {
                String::new()
            } else {
                format!("?{query}")
            }
        );
        return (StatusCode::FOUND, [(header::LOCATION, loc)]).into_response();
    }
    if !app.public && !cap_ok {
        let Some(cap) = app_cap(&st, &app) else {
            return private_page();
        };
        let ok = |t: &str| {
            app.view_token_hash
                .as_deref()
                .is_some_and(|h| util::ct_eq(&util::sha256_hex(t), h))
        };
        // only the right view link is orch's: any other `token` parameter belongs to the app and is
        // judged by the cookie below (ORCH-5616)
        let view_link = |p: &str| p.strip_prefix("token=").is_some_and(ok);
        let qtoken = query
            .split('&')
            .find(|p| view_link(p))
            .and_then(|p| p.strip_prefix("token="));
        if let Some(t) = qtoken {
            let rest_q: Vec<&str> = query
                .split('&')
                .filter(|p| !view_link(p) && !p.is_empty())
                .collect();
            let loc = format!(
                "/a/{name}/~{cap}/{rest}{}",
                if rest_q.is_empty() {
                    String::new()
                } else {
                    format!("?{}", rest_q.join("&"))
                }
            );
            let secure = if listener_url(&st, &req).starts_with("https") {
                "; Secure"
            } else {
                ""
            };
            let cookie = format!(
                "{}={t}; HttpOnly; SameSite=Lax; Path=/a/{name}/{secure}",
                cookie_name(&name)
            );
            return (
                StatusCode::FOUND,
                [(header::LOCATION, loc), (header::SET_COOKIE, cookie)],
            )
                .into_response();
        }
        match cookie_values(&req, &cookie_name(&name))
            .into_iter()
            .find(|c| ok(c))
        {
            Some(_) => {
                // navigation with the cookie: move to the capability path, where the sandboxed
                // page's own CSS, JS, images and fetch() calls are authorized without a cookie
                if req.method() == axum::http::Method::GET
                    || req.method() == axum::http::Method::HEAD
                {
                    let loc = format!(
                        "/a/{name}/~{cap}/{rest}{}",
                        if query.is_empty() {
                            String::new()
                        } else {
                            format!("?{query}")
                        }
                    );
                    return (StatusCode::FOUND, [(header::LOCATION, loc)]).into_response();
                }
                // the cookie is SameSite=Lax, and a frame address on a sibling name (`publish-view.<domain>`)
                // is the same site: a write with it comes only from this address itself (ORCH-4214)
                let origin = crate::config::origin_of(listener_url(&st, &req));
                if !same_origin_write(&req, &origin) {
                    return crate::web::notice(
                        403,
                        "lock",
                        "This app is private",
                        "Open the app from its own link.",
                        false,
                    );
                }
            }
            _ => return private_page(),
        }
    }
    if app.status == "stopped" {
        return paused_page();
    }
    if app.stack == "static" {
        let Some(path) = percent_decode(&rest) else {
            return text(404, "Not found.");
        };
        return serve_static(&st, &app, &path, range_of(&req), plain_load(&req)).await;
    }
    proxy(&st, &app, &rest, &query, req, false).await
}

// ---------- apps on their own host name (ORCH-2646) ----------

/// Cookie that holds a private app's capability on its own host (host-only, never sent to the app).
const HOST_COOKIE: &str = "orch_app";

/// `https` unless the server itself runs on plain http (tests, a local try-out). Also for a host name on the
/// private listener (ORCH-4443): a service worker needs https, so the operator puts one in front of it even
/// when the private address itself is plain http.
fn host_scheme(st: &State) -> &'static str {
    if st.cfg.public_url.starts_with("http://") {
        "http"
    } else {
        "https"
    }
}

/// The old address `/a/<name>/...` of an app that has its own host name: a temporary redirect there,
/// keeping the rest of the path and the query (a `~<cap>` or a token is redeemed on the host).
fn moved_to_own_host(st: &State, name: &str, req: &Request) -> Option<Response> {
    let app = visible(
        db::get_app(&st.db.lock().unwrap(), name).ok().flatten(),
        req,
    )?;
    // `visible` keeps the app to the listener it belongs to, so its host name is on that listener too
    if app.reach != "public" && app.reach != "private" {
        return None;
    }
    let host = st.cfg.host_of(&app.name, &app.workspace)?;
    // the path as the browser sent it (still percent-encoded), minus `/a/<name>`
    let raw = req.uri().path();
    let after = raw
        .strip_prefix("/a/")
        .and_then(|r| r.find('/').map(|i| &r[i + 1..]))
        .unwrap_or("");
    // an open app needs no secret address on its own host: an old `~<cap>` address moves to the plain path.
    // Only on the private network did an open app have one; on the internet a `~` path is the app's own
    let after = if app.public && capped(&app) && after.starts_with('~') {
        after.find('/').map_or("", |i| &after[i + 1..])
    } else {
        after
    };
    let q = req
        .uri()
        .query()
        .map(|q| format!("?{q}"))
        .unwrap_or_default();
    let loc = format!("{}://{host}/{after}{q}", host_scheme(st));
    Some(
        (
            StatusCode::TEMPORARY_REDIRECT,
            [
                (header::LOCATION, loc),
                (header::CACHE_CONTROL, "no-store".to_string()),
                (header::REFERRER_POLICY, "no-referrer".to_string()),
            ],
        )
            .into_response(),
    )
}

/// Set-Cookie an app on its own host may send: any path and prefix, but host-only (no Domain, so never
/// a cookie for the parent domain or a sibling) and never an `orch_` name.
fn host_cookie_allowed(v: &str) -> bool {
    let mut parts = v.split(';');
    let cname = parts
        .next()
        .unwrap_or("")
        .split('=')
        .next()
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    !cname.is_empty()
        && !cname.starts_with("orch_")
        && !parts.any(|a| {
            a.split_once('=')
                .map_or(a, |(k, _)| k)
                .trim()
                .eq_ignore_ascii_case("domain")
        })
}

/// A private app's cookie is SameSite=Lax, and every sibling `*.<domain>` name is the same site: a write
/// (anything but GET/HEAD/OPTIONS) is let through only when the browser says it comes from the app's own
/// origin, or says nothing (a non-browser client).
fn same_origin_write(req: &Request, origin: &str) -> bool {
    use axum::http::Method;
    if matches!(*req.method(), Method::GET | Method::HEAD | Method::OPTIONS) {
        return true;
    }
    let h = req.headers();
    if let Some(o) = h.get(header::ORIGIN) {
        if o.as_bytes() != origin.as_bytes() {
            return false;
        }
    }
    h.get("sec-fetch-site")
        .is_none_or(|v| v.as_bytes() == b"same-origin" || v.as_bytes() == b"none")
}

/// With a preview frame address set (ORCH-4214): a write (anything but GET/HEAD/OPTIONS)
/// with cookies that does not come from the address it arrived on (public or private-network; a private name on
/// the frame's domain is the same site too). The frame runs shared HTML; on a sibling name of the
/// public address it is the same site, so the browser sends an app's SameSite=Lax cookies (orch's or the app's
/// own) along. Headers alone cannot tell the frame apart once it hides its origin (`Origin: null` after
/// no-referrer or a redirect through another site, `Sec-Fetch-Site` then says cross-site), so such a write loses
/// its cookies: it reaches a public app signed out, a private app answers 401. Not a refusal, so a cookie a page
/// tossed onto the whole domain cannot block apps. WebSockets are never forwarded (see `proxy`).
fn cross_origin_cookie_write(st: &State, req: &Request) -> bool {
    st.cfg.frame_url.is_some()
        && req.headers().contains_key(header::COOKIE)
        && !same_origin_write(req, &crate::config::origin_of(listener_url(st, req)))
}

/// `%XX` decoded; None for a broken escape or bytes that are not UTF-8.
fn percent_decode(s: &str) -> Option<String> {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' {
            let h = std::str::from_utf8(b.get(i + 1..i + 3)?).ok()?;
            out.push(u8::from_str_radix(h, 16).ok()?);
            i += 3;
        } else {
            out.push(b[i]);
            i += 1;
        }
    }
    String::from_utf8(out).ok()
}

/// What a proxied response may not carry on an app's own host.
fn sanitize_own_host(resp: &mut Response) {
    let h = resp.headers_mut();
    // its "cookies" part clears cookies of the whole registrable domain (severin.io and every sibling)
    h.remove("clear-site-data");
    let kept: Vec<_> = h
        .get_all(header::SET_COOKIE)
        .iter()
        .filter(|v| v.to_str().is_ok_and(host_cookie_allowed))
        .cloned()
        .collect();
    h.remove(header::SET_COOKIE);
    for v in kept {
        h.append(header::SET_COOKIE, v);
    }
}

pub(crate) fn not_here(st: &State) -> Response {
    crate::web::on_app_host(st, notice_gone())
}

/// A request on an app's own host name: the whole path belongs to the app. Its own origin, so no
/// sandbox and no CORS answer from here; cookies and storage work. Only apps owned by the workspace the
/// operator named, and only on their own listener: reach public on the public one, reach private on the
/// private-network one (ORCH-4443). The link check of a private app is the same on both.
pub async fn serve_host(
    st: State,
    ah: crate::config::AppHost,
    listener: crate::Listener,
    req: Request,
) -> Response {
    // the caller names its listener: nothing is guessed from a missing request mark
    let reach = match listener {
        crate::Listener::Private => "private",
        crate::Listener::Public => "public",
    };
    let app = db::get_app(&st.db.lock().unwrap(), &ah.app)
        .ok()
        .flatten()
        .filter(|a| a.workspace == ah.workspace && a.reach == reach);
    let Some(app) = app else {
        return not_here(&st);
    };
    let query = req.uri().query().unwrap_or("").to_string();
    let rest = req.uri().path().trim_start_matches('/').to_string();
    let resp = host_inner(&st, &app, &ah.host, rest, query, req).await;
    let mut resp = crate::web::on_app_host(&st, resp);
    if !app.public {
        resp.headers_mut()
            .insert(header::CACHE_CONTROL, "private, no-store".parse().unwrap());
    }
    resp
}

async fn host_inner(
    st: &State,
    app: &AppRow,
    host: &str,
    rest: String,
    query: String,
    req: Request,
) -> Response {
    if app
        .expires_at
        .as_deref()
        .is_some_and(|e| e <= util::now().as_str())
    {
        return crate::web::notice(
            410,
            "clock",
            "This app has expired",
            "It is no longer available. Ask the owner to share it again.",
            false,
        );
    }
    let mut rest = rest;
    // an open app on the private network: on /a/ its secret address keeps writes of outside pages out; on its own
    // host name the browser's Origin does (ORCH-4443), so a page on the internet cannot write to it
    if app.public
        && app.reach == "private"
        && !same_origin_write(&req, &format!("{}://{host}", host_scheme(st)))
    {
        return private_page();
    }
    if !app.public {
        let Some(cap) = app_cap(st, app) else {
            return private_page();
        };
        let origin = format!("{}://{host}", host_scheme(st));
        if !same_origin_write(&req, &origin) {
            return private_page();
        }
        // every `orch_app` cookie the browser sent, as under /a/ (ORCH-4214): one a sibling name set for the
        // whole domain can stand before the real one and must not lock the visitor out
        let signed_in = cookie_values(&req, HOST_COOKIE)
            .iter()
            .any(|c| util::ct_eq(c, &cap));
        // a view token in the address or an old `~<cap>` address: keep it in a host-only cookie and
        // move to the clean address (temporary, not cached, no referrer). Only the right one is orch's:
        // any other `token` parameter or `~` path belongs to the app and is judged by the cookie below
        // (ORCH-5616)
        let mut redeem = false;
        if let Some((c, inner)) = split_cap(&rest) {
            if util::ct_eq(c, &cap) {
                redeem = true;
                rest = inner.to_string();
            }
        }
        let view_link = |p: &str| {
            p.strip_prefix("token=").is_some_and(|t| {
                app.view_token_hash
                    .as_deref()
                    .is_some_and(|h| util::ct_eq(&util::sha256_hex(t), h))
            })
        };
        if query.split('&').any(view_link) {
            redeem = true;
        }
        if redeem {
            if req.method() != axum::http::Method::GET && req.method() != axum::http::Method::HEAD {
                return private_page();
            }
            let rest_q: Vec<&str> = query
                .split('&')
                .filter(|p| !view_link(p) && !p.is_empty())
                .collect();
            // absolute on the app's own host: a path such as `//elsewhere` stays a path here
            let loc = format!(
                "{origin}/{}{}",
                rest.trim_start_matches(['/', '\\']),
                if rest_q.is_empty() {
                    String::new()
                } else {
                    format!("?{}", rest_q.join("&"))
                }
            );
            let secure = if host_scheme(st) == "https" {
                "; Secure"
            } else {
                ""
            };
            let cookie = format!("{HOST_COOKIE}={cap}; HttpOnly; SameSite=Lax; Path=/{secure}");
            return (
                StatusCode::FOUND,
                [
                    (header::LOCATION, loc),
                    (header::SET_COOKIE, cookie),
                    (header::CACHE_CONTROL, "no-store".to_string()),
                    (header::REFERRER_POLICY, "no-referrer".to_string()),
                ],
            )
                .into_response();
        }
        if !signed_in {
            return private_page();
        }
    }
    if app.status == "stopped" {
        return paused_page();
    }
    if app.stack == "static" {
        // files by their decoded names, as under /a/<name>/ (serve_static refuses `..` and dot names after this)
        let Some(path) = percent_decode(&rest) else {
            return text(404, "Not found.");
        };
        return serve_static(st, app, &path, range_of(&req), plain_load(&req)).await;
    }
    proxy(st, app, &rest, &query, req, true).await
}

const HOP_BY_HOP: [&str; 8] = [
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
];

/// True when an app may receive this Authorization value: a `Bearer` value (an API key its phone app
/// sends) that holds none of this server's own keys (workspace `orp_`, app view `apv_`, in any case).
/// Basic and Digest never pass: a browser keeps those per origin, and every app shares this origin, so
/// one app could ask for another app's saved login.
fn app_authorization(v: &axum::http::HeaderValue) -> bool {
    let Ok(s) = v.to_str() else {
        return false;
    };
    let low = s.to_ascii_lowercase();
    low.starts_with("bearer ") && !low.contains("orp_") && !low.contains("apv_")
}

async fn proxy(
    st: &State,
    app: &AppRow,
    rest: &str,
    query: &str,
    req: Request,
    own_host: bool,
) -> Response {
    // WebSockets are not forwarded (the proxy speaks plain HTTP request/response)
    if req.headers().contains_key(header::UPGRADE) {
        return crate::web::notice(
            501,
            "offline",
            "This app can\u{2019}t use WebSockets here.",
            "Plain page loads and live updates over normal requests work.",
            false,
        );
    }
    // count the request first: an app with requests in flight never sleeps (only where apps sleep)
    let guard = (st.cfg.idle_secs > 0).then(|| InFlight::new(st, &app.name));
    let woken;
    let app = if st.cfg.idle_secs > 0 && is_sleeping(st, &app.name) {
        let fresh = match wake(st, &app.name).await {
            Ok(a) => a,
            Err(r) => return *r,
        };
        // the caller was authorized for the OLD row: refuse if access changed meanwhile
        if let Some(r) = access_changed(app, &fresh) {
            return r;
        }
        woken = fresh;
        &woken
    } else {
        app
    };
    // route to the port of THIS app's live process, not the port in a row read before (stale after a
    // redeploy or a wake): a request can never reach another app's process
    let Some(port) = st.runner.live_port(&app.name) else {
        return offline_page();
    };
    // the row may have changed between the caller's read and now (a redeploy swaps the process)
    match db::get_app(&st.db.lock().unwrap(), &app.name) {
        Ok(Some(fresh)) => {
            if let Some(r) = access_changed(app, &fresh) {
                return r;
            }
        }
        _ => return notice_gone(),
    }
    let uri = format!(
        "http://127.0.0.1:{}/{}{}",
        port,
        rest,
        if query.is_empty() {
            String::new()
        } else {
            format!("?{query}")
        }
    );
    let (parts, body) = req.into_parts();
    let mut b = axum::http::Request::builder().method(parts.method).uri(uri);
    for (k, v) in parts.headers.iter() {
        let n = k.as_str();
        if k == header::HOST
            || HOP_BY_HOP.contains(&n)
            || k == header::COOKIE
            || (k == header::AUTHORIZATION && !app_authorization(v))
            || n.starts_with("x-orch-")
        {
            continue;
        }
        b = b.header(k, v);
    }
    // keep the app's own cookies; drop orch ones (private-app tokens, admin)
    let others: Vec<String> = parts
        .headers
        .get_all(header::COOKIE)
        .iter()
        .flat_map(|h| {
            h.to_str()
                .unwrap_or("")
                .split(';')
                .map(|s| s.trim().to_string())
                .collect::<Vec<_>>()
        })
        // orch's own cookies (private-app tokens and caps, admin) never reach the app
        .filter(|c| !c.is_empty() && !c.starts_with("orch_"))
        .collect();
    if !others.is_empty() {
        b = b.header(header::COOKIE, others.join("; "));
    }
    let Ok(r) = b.body(body) else {
        return text(400, "Bad request.");
    };
    match st.http.request(r).await {
        Ok(resp) => {
            let mut resp = resp.map(Body::new);
            if own_host {
                sanitize_own_host(&mut resp);
            } else {
                sanitize_proxied(&mut resp, app);
            }
            // the request stays in flight until the body is done (SSE, long downloads)
            match guard {
                Some(g) => resp.map(|b| Body::new(Guarded { inner: b, _g: g })),
                None => resp,
            }
        }
        Err(_) => offline_page(),
    }
}

/// Marks an app as used now.
fn touch(st: &State, name: &str) {
    let mut g = st.sleep.activity.lock().unwrap();
    g.entry(name.to_string()).or_insert((Instant::now(), 0)).0 = Instant::now();
}

/// One request in flight to an app; counts down on drop (errors and disconnects too).
struct InFlight {
    st: State,
    name: String,
}

impl InFlight {
    fn new(st: &State, name: &str) -> Self {
        let mut g = st.sleep.activity.lock().unwrap();
        let e = g.entry(name.to_string()).or_insert((Instant::now(), 0));
        e.0 = Instant::now();
        e.1 += 1;
        InFlight {
            st: st.clone(),
            name: name.to_string(),
        }
    }
}

impl Drop for InFlight {
    fn drop(&mut self) {
        let mut g = self.st.sleep.activity.lock().unwrap();
        if let Some(e) = g.get_mut(&self.name) {
            e.0 = Instant::now();
            e.1 = e.1.saturating_sub(1);
        }
    }
}

/// Response body that holds the in-flight guard until it is dropped.
struct Guarded {
    inner: Body,
    _g: InFlight,
}

impl http_body::Body for Guarded {
    type Data = Bytes;
    type Error = axum::Error;
    fn poll_frame(
        mut self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
    ) -> std::task::Poll<Option<Result<http_body::Frame<Bytes>, axum::Error>>> {
        std::pin::Pin::new(&mut self.inner).poll_frame(cx)
    }
    fn is_end_stream(&self) -> bool {
        self.inner.is_end_stream()
    }
    fn size_hint(&self) -> http_body::SizeHint {
        self.inner.size_hint()
    }
}

/// Stops apps that got no request for `idle_secs` (container mode). Runs every `sleep_sweep_secs`; tests call it.
pub async fn sleep_sweep(st: &State) {
    let idle = Duration::from_secs(st.cfg.idle_secs);
    if st.cfg.idle_secs == 0 {
        return;
    }
    let (apps, awake) = {
        let c = st.db.lock().unwrap();
        (db::all_apps(&c), db::ops_apps(&c, "awake"))
    };
    // not knowing which apps stay awake, none is put to sleep
    let (Some(apps), Some(awake)) = (
        db::read_or_log("the apps that may sleep", apps),
        db::read_or_log("the apps that stay awake", awake),
    ) else {
        return;
    };
    for a in apps
        .into_iter()
        .filter(|a| a.status == "running" && a.stack != "static" && !awake.contains(&a.name))
    {
        let taken;
        let due = |st: &State| -> bool {
            if !st.runner.is_alive(&a.name) {
                return false;
            }
            let mut g = st.sleep.activity.lock().unwrap();
            let e = g.entry(a.name.clone()).or_insert((Instant::now(), 0));
            e.1 == 0 && e.0.elapsed() > idle
        };
        if !due(st) {
            continue;
        }
        {
            let _g = st.app_lock.lock().await;
            // re-check under the lock: stopped, deleted or redeployed meanwhile
            let found = db::get_app(&st.db.lock().unwrap(), &a.name);
            if !matches!(found, Ok(Some(r)) if r.status == "running" && r.stack != "static") {
                continue;
            }
            // decide and mark sleeping in one step: a request that arrives after this wakes the app
            let act = st.sleep.activity.lock().unwrap();
            let Some(e) = act.get(&a.name) else { continue };
            if e.1 != 0 || e.0.elapsed() <= idle || !st.runner.is_alive(&a.name) {
                continue;
            }
            st.sleep.sleeping.lock().unwrap().insert(a.name.clone());
            // take the process out under the locks; the slow stop below hits exactly this handle,
            // never "whatever runs under the name" (a request may have woken a new one by then)
            taken = st.runner.take(&a.name);
        }
        if let Some(p) = taken {
            st.runner.stop_taken(p).await;
        }
        tracing::info!("app {} sleeps (idle)", a.name);
    }
}

/// Seconds before the next start of an app that keeps ending: 30, 60, 120 ... at most 10 minutes.
fn start_pause(tries: u32) -> Duration {
    Duration::from_secs(if tries == 0 {
        0
    } else {
        (30u64 << (tries - 1).min(5)).min(600)
    })
}

/// Apps the operator keeps awake (ORCH-5269): starts each one that should run and does not (server start, asleep
/// when the setting came, ended by itself), with growing pauses while it keeps ending.
pub async fn keep_awake(st: &State) {
    let names = db::ops_apps(&st.db.lock().unwrap(), "awake").unwrap_or_default();
    for name in names {
        let next = st.care.starts.lock().unwrap().get(&name).copied();
        if st.runner.is_alive(&name) {
            // ten good minutes: the next end starts at the short pause again
            if next.is_some_and(|(_, t)| t.elapsed() > Duration::from_secs(600)) {
                st.care.starts.lock().unwrap().remove(&name);
            }
            continue;
        }
        if next.is_some_and(|(n, t)| t.elapsed() < start_pause(n)) {
            continue;
        }
        {
            let _g = st.app_lock.lock().await;
            // again under the lock: stopped, deleted, or being started by someone else
            let row = db::get_app(&st.db.lock().unwrap(), &name);
            if !matches!(row, Ok(Some(r)) if r.status == "running" && r.stack != "static")
                || st.runner.is_alive(&name)
            {
                continue;
            }
            if let Some(why) = st.runner.exit_code(&name) {
                tracing::warn!(app = %name, "an app that must stay awake ended by itself ({why}), starting it again");
                let why = if why == "exit code 137" {
                    "stopped by force, often because its memory was full".to_string()
                } else {
                    why
                };
                st.care
                    .ended
                    .lock()
                    .unwrap()
                    .insert(name.clone(), (util::now(), why));
            }
            // the start is a wake: it holds the global lock only for moments
            st.sleep.sleeping.lock().unwrap().insert(name.clone());
            st.sleep.cooldown.lock().unwrap().remove(&name);
            let mut g = st.care.starts.lock().unwrap();
            let e = g.entry(name.clone()).or_insert((0, Instant::now()));
            *e = (e.0.saturating_add(1), Instant::now());
        }
        if wake(st, &name).await.is_err() {
            // shown as failed, not as asleep; the next look tries again
            let _g = st.app_lock.lock().await;
            if !st.runner.is_alive(&name) {
                st.sleep.sleeping.lock().unwrap().remove(&name);
            }
        }
    }
}

fn notice_gone() -> Response {
    crate::web::notice(
        404,
        "link",
        "This app isn\u{2019}t available",
        "Check the link or ask the sender for a new one.",
        false,
    )
}

/// Compares what the request was authorized against with the row now: None = same access.
pub fn access_changed(old: &AppRow, new: &AppRow) -> Option<Response> {
    if new.reach != old.reach {
        return Some(notice_gone());
    }
    if new.status == "stopped" {
        return Some(paused_page());
    }
    if new
        .expires_at
        .as_deref()
        .is_some_and(|e| e <= util::now().as_str())
    {
        return Some(crate::web::notice(
            410,
            "clock",
            "This app has expired",
            "It is no longer available. Ask the owner to share it again.",
            false,
        ));
    }
    if new.workspace != old.workspace
        || new.public != old.public
        || new.view_token_hash != old.view_token_hash
    {
        return Some(private_page());
    }
    // same access, other stack (a redeploy switched static <-> process meanwhile): the caller's row
    // says how to serve, so this request is not served; it may simply try again
    if new.stack != old.stack {
        return Some(offline_page());
    }
    None
}

const WAKE_COOLDOWN: Duration = Duration::from_secs(30);

fn wake_503() -> Box<Response> {
    Box::new(crate::web::notice(
        503,
        "offline",
        "This app could not start",
        "Try again in a moment.",
        true,
    ))
}

/// Frees a reserved port when dropped.
struct Reserved {
    st: State,
    port: Option<u16>,
}

impl Drop for Reserved {
    fn drop(&mut self) {
        if let Some(p) = self.port {
            self.st.sleep.reserved_ports.lock().unwrap().remove(&p);
        }
    }
}

/// Starts a sleeping app for a request. One wake per app at a time (others wait for it), at most 4 wakes at once.
/// The start runs in a task of its own, like a deploy: when the visitor goes away meanwhile, it still finishes
/// or cleans up, and no process stays under `<name>~wake` (ORCH-5027).
async fn wake(st: &State, name: &str) -> Result<AppRow, Box<Response>> {
    let lock = wake_lock(st, name);
    // waiting for an earlier wake ends with the visitor; only the wake itself is a task
    let turn = lock.lock_owned().await;
    let (st, name) = (st.clone(), name.to_string());
    tokio::spawn(async move {
        let _turn = turn;
        wake_now(&st, &name).await
    })
    .await
    .unwrap_or_else(|_| Err(wake_503()))
}

/// The global app_lock is only taken briefly (re-check before, commit after), never during the start.
async fn wake_now(st: &State, name: &str) -> Result<AppRow, Box<Response>> {
    let t0 = Instant::now();
    // a failed wake is not retried for 30 s
    if st
        .sleep
        .cooldown
        .lock()
        .unwrap()
        .get(name)
        .is_some_and(|t| t.elapsed() < WAKE_COOLDOWN)
    {
        return Err(wake_503());
    }
    let _slot = st.sleep.wake_slots.acquire().await;
    // a dead leftover entry of an earlier run goes first, outside the global lock (a live process is never touched)
    if is_sleeping(st, name) && !st.runner.is_alive(name) {
        st.runner.stop(name).await;
    }
    let (row, m, port, _reserved) = {
        let _g = st.app_lock.lock().await;
        let found = db::get_app(&st.db.lock().unwrap(), name);
        let row = match found {
            Ok(Some(r)) => r,
            _ => return Err(Box::new(notice_gone())),
        };
        if row.status == "stopped" {
            return Err(Box::new(paused_page()));
        }
        if !is_sleeping(st, name) {
            return Ok(row); // woken by an earlier request, or restarted
        }
        if row.stack == "docker" && !crate::runner::docker_apps_enabled() {
            return Err(wake_fail(st, name, "docker apps are disabled".into()));
        }
        // stay awake comes here in every sandbox mode, also for an app whose start the rule refused (#5832)
        let allowed = one_workspace(&st.db.lock().unwrap(), &row.workspace);
        if let Err(e) = allowed {
            let _ = std::fs::write(st.cfg.log_path(name), format!("{}\n", e.message));
            return Err(wake_fail(st, name, e.message));
        }
        let dir = PathBuf::from(&row.code_dir);
        let Ok(m) = parse_manifest(&dir) else {
            return Err(wake_fail(st, name, "bad manifest".into()));
        };
        let mut reserved = Reserved {
            st: st.clone(),
            port: None,
        };
        // the stored port is reserved by the DB row (choose_port skips it): reuse it
        let port = if row.port != 0 && std::net::TcpListener::bind(("127.0.0.1", row.port)).is_ok()
        {
            row.port
        } else {
            match choose_port(st) {
                Ok(p) => {
                    st.sleep.reserved_ports.lock().unwrap().insert(p);
                    reserved.port = Some(p);
                    p
                }
                Err(_) => return Err(wake_fail(st, name, "no free app port".into())),
            }
        };
        (row, m, port, reserved)
    };
    let dir = PathBuf::from(&row.code_dir);
    let key = format!("{name}~wake");
    if let Err(f) = start_and_check(st, &key, name, &dir, &m, port, 25).await {
        // stopped or deleted meanwhile (that ends this start): say so, and no cooldown for it
        let _g = st.app_lock.lock().await;
        let found = db::get_app(&st.db.lock().unwrap(), name);
        return Err(match found {
            Ok(None) => Box::new(notice_gone()),
            Ok(Some(r)) if r.status == "stopped" => Box::new(paused_page()),
            _ => wake_fail(st, name, f.log),
        });
    }
    // commit: still the same app, still asleep, not stopped/deleted/redeployed meanwhile
    let _g = st.app_lock.lock().await;
    let found = db::get_app(&st.db.lock().unwrap(), name);
    let mut cur = match found {
        Ok(Some(r)) if r.code_dir == row.code_dir && is_sleeping(st, name) => r,
        Ok(None) => {
            st.runner.stop(&key).await;
            return Err(Box::new(notice_gone()));
        }
        Ok(Some(r)) if r.status == "stopped" => {
            st.runner.stop(&key).await;
            return Err(Box::new(paused_page()));
        }
        // restarted or redeployed by someone else meanwhile: serve theirs if it runs
        Ok(Some(r)) if r.status == "running" && st.runner.is_alive(name) => {
            st.runner.stop(&key).await;
            return Ok(r);
        }
        _ => {
            st.runner.stop(&key).await;
            return Err(wake_503());
        }
    };
    st.runner.rename(&key, name);
    if cur.port != port {
        // fallback port (the stored one was not free); `_reserved` is released after this
        cur.port = port;
        let _ = db::put_app(&st.db.lock().unwrap(), &cur, &cur.updated_at.clone());
    }
    st.sleep.sleeping.lock().unwrap().remove(name);
    st.sleep.cooldown.lock().unwrap().remove(name);
    tracing::info!("app {name} woke in {} ms", t0.elapsed().as_millis());
    Ok(cur)
}

/// Failed wake: log once, start the cooldown. The app stays asleep (not failed).
fn wake_fail(st: &State, name: &str, why: String) -> Box<Response> {
    // the app's output is data: logged as an escaped field, never as raw lines
    tracing::warn!(app = %name, log = ?util::tail(&why, 1500), "app could not wake (no new try for 30 s)");
    st.sleep
        .cooldown
        .lock()
        .unwrap()
        .insert(name.to_string(), Instant::now());
    wake_503()
}

/// A file's ending in lower case: `Photo.JPG` is a picture like `photo.jpg`.
fn ext_of(p: &FsPath) -> String {
    p.extension()
        .and_then(|e| e.to_str())
        .unwrap_or("")
        .to_ascii_lowercase()
}

pub(crate) fn content_type(p: &FsPath) -> &'static str {
    match ext_of(p).as_str() {
        "html" | "htm" | "md" => "text/html; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "js" | "mjs" => "text/javascript; charset=utf-8",
        "json" => "application/json",
        "txt" | "csv" => "text/plain; charset=utf-8",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "gif" => "image/gif",
        "webp" => "image/webp",
        "ico" => "image/x-icon",
        "pdf" => "application/pdf",
        "woff2" => "font/woff2",
        "wasm" => "application/wasm",
        _ => "application/octet-stream",
    }
}

/// The Range header of a request (ORCH-4245: files on the disk and in S3 answer one byte range).
fn range_of(req: &Request) -> Option<String> {
    crate::ranges::range_header(req.headers())
}

/// A load the browser does not check against CORS (`<img>`, `<audio>`, `<video>` without `crossorigin`): only
/// such a load may be sent on to the store, which answers without `Access-Control-Allow-Origin`. A script's
/// `fetch()`, a `crossorigin` picture (canvas, WebGL) or Web Audio says `Sec-Fetch-Mode: cors` (a browser too
/// old for that header still sends `Origin`), and a redirect would end blocked in the sandboxed page (ORCH-5481).
fn plain_load(req: &Request) -> bool {
    match req.headers().get("sec-fetch-mode") {
        Some(m) => m.as_bytes().eq_ignore_ascii_case(b"no-cors"),
        None => !req.headers().contains_key(header::ORIGIN),
    }
}

/// A static app's file. `st` finds a big file the mover put in S3 (ORCH-4026): it streams from there, or
/// for pictures, audio and video of an app open to everyone, the browser gets a short presigned redirect
/// when the load is a `plain` one (see `plain_load`).
async fn serve_static(
    st: &State,
    app: &AppRow,
    rest: &str,
    range: Option<String>,
    plain: bool,
) -> Response {
    let root = PathBuf::from(&app.code_dir);
    let mut p = root.clone();
    let mut parts = Vec::new();
    for c in rest.split('/').filter(|c| !c.is_empty()) {
        if c == ".." || c.starts_with('.') {
            return text(404, "Not found.");
        }
        p.push(c);
        parts.push(c);
    }
    if p.is_dir() {
        let h = p.join("index.html");
        p = if h.is_file() { h } else { p.join("index.md") };
        // a folder opened without its slash: send the browser to the slash, or the page's own
        // relative links (look.css, the next page) point one folder too high
        if let (Some(last), false, true) = (parts.last(), rest.ends_with('/'), p.is_file()) {
            let to = format!("{}/", crate::s3::uri_encode(last, true));
            return (StatusCode::TEMPORARY_REDIRECT, [(header::LOCATION, to)]).into_response();
        }
    }
    if p == root.join("app.toml") {
        return text(404, "Not found.");
    }
    if !p.is_file() {
        if st.s3.is_some() && !parts.is_empty() {
            if let Some(o) = crate::bigfiles::app_object(st, app, &parts.join("/")) {
                let open = plain && app.public && app.reach != "private";
                return crate::bigfiles::serve_object(
                    st,
                    &o,
                    crate::bigfiles::media_type(&p),
                    range.as_deref(),
                    open,
                    false,
                )
                .await;
            }
        }
        return text(404, "Not found.");
    }
    let ext = ext_of(&p);
    if ext == "md" {
        let Ok(bytes) = std::fs::read(&p) else {
            return text(404, "Not found.");
        };
        let html = crate::web::markdown_page(&app.name, &String::from_utf8_lossy(&bytes));
        return ([(header::CONTENT_TYPE, "text/html; charset=utf-8")], html).into_response();
    }
    if ext == "html" || ext == "htm" {
        // small pages: add a default <title> / lang when missing (13B); big ones stream as-is
        if std::fs::metadata(&p).is_ok_and(|m| m.len() <= 4 << 20) {
            let Ok(bytes) = std::fs::read(&p) else {
                return text(404, "Not found.");
            };
            let html = crate::util::with_default_head(&bytes, &app.name);
            return (
                [
                    (header::CONTENT_TYPE, "text/html; charset=utf-8"),
                    (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
                ],
                html,
            )
                .into_response();
        }
    }
    let Ok(file) = tokio::fs::File::open(&p).await else {
        return text(404, "Not found.");
    };
    let Ok(len) = file.metadata().await.map(|m| m.len()) else {
        return text(404, "Not found.");
    };
    // the same table as for a file the mover put in S3: sound and video play from the disk too
    let kind = crate::bigfiles::media_type(&p);
    crate::ranges::file_response(file, len, range.as_deref(), kind).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn node_install_uses_ci_only_with_a_lockfile() {
        let d = std::env::temp_dir().join(format!("orch-node-install-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(d.join("package.json"), "{}").unwrap();
        assert_eq!(
            node_install(&d),
            "npm install --omit=dev --no-audit --no-fund"
        );
        std::fs::write(d.join("package-lock.json"), "{}").unwrap();
        assert_eq!(node_install(&d), "npm ci --omit=dev");
        let _ = std::fs::remove_dir_all(&d);
    }

    fn manifest(stack: &str) -> Manifest {
        Manifest {
            name: "demo".into(),
            about: String::new(),
            stack: stack.into(),
            start: None,
            health: Some("/health".into()),
            test: None,
            store: "none".into(),
            reach: "public".into(),
            auth: None,
            public: None,
        }
    }

    #[test]
    fn docker_stack_needs_container_mode_and_a_dockerfile() {
        let d = tempfile::tempdir().unwrap();
        let m = manifest("docker");
        let e = check_manifest(&m, d.path(), false).unwrap_err();
        assert!(
            format!("{e:?}").contains("This server doesn't run apps with their own Dockerfile.")
        );
        assert!(check_manifest(&m, d.path(), true).is_err(), "no Dockerfile");
        std::fs::write(d.path().join("Dockerfile"), "FROM scratch\n").unwrap();
        assert!(check_manifest(&m, d.path(), true).is_ok());
        let mut no_health = manifest("docker");
        no_health.health = None;
        assert!(check_manifest(&no_health, d.path(), true).is_err());
        // python/node still need start
        assert!(check_manifest(&manifest("python"), d.path(), false).is_err());
    }

    #[test]
    fn dockerfile_with_syntax_directive_is_refused() {
        let d = tempfile::tempdir().unwrap();
        std::fs::write(
            d.path().join("Dockerfile"),
            "# syntax=evil/x\nFROM scratch\n",
        )
        .unwrap();
        assert!(check_manifest(&manifest("docker"), d.path(), true).is_err());
    }
}
