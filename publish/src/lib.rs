//! orch-publish: encrypted file links (/f/) and small apps (/a/), see docs/publish.md.
pub mod admin;
pub mod api;
pub mod appenv;
pub mod apps;
pub mod backup;
pub mod bigfiles;
pub mod card;
pub mod cli;
pub mod config;
pub mod db;
pub mod dnstxt;
pub mod domains;
pub mod err;
pub mod files;
pub mod listen;
pub mod look;
pub mod preview;
pub mod ranges;
pub mod rawfiles;
pub mod runner;
pub mod s3;
pub mod sweep;
pub mod update;
pub mod util;
pub mod web;

use axum::body::Body;
use axum::routing::{any, get, post};
use axum::Router;
use std::sync::{Arc, Mutex};

pub use config::{check_admin_listen, resolve_admin_listen, Config};

pub type Http =
    hyper_util::client::legacy::Client<hyper_util::client::legacy::connect::HttpConnector, Body>;

/// In-memory state for scale to zero (see apps.rs).
pub struct SleepState {
    /// per app: last request time and requests in flight
    pub activity: Mutex<std::collections::HashMap<String, (std::time::Instant, usize)>>,
    /// apps stopped for idleness (DB status stays "running"); they wake on the next request
    pub sleeping: Mutex<std::collections::HashSet<String>>,
    /// failed wakes: no new try for 30 s
    pub cooldown: Mutex<std::collections::HashMap<String, std::time::Instant>>,
    /// ports picked for a start that is not yet in the DB or the runner (choose_port skips them)
    pub reserved_ports: Mutex<std::collections::HashSet<u16>>,
    /// at most 4 apps start for a wake at the same time
    pub wake_slots: tokio::sync::Semaphore,
    /// one wake at a time per app
    pub wake: Mutex<std::collections::HashMap<String, Arc<tokio::sync::Mutex<()>>>>,
}

impl SleepState {
    fn new() -> Self {
        SleepState {
            activity: Default::default(),
            sleeping: Default::default(),
            cooldown: Default::default(),
            reserved_ports: Default::default(),
            wake_slots: tokio::sync::Semaphore::new(4),
            wake: Default::default(),
        }
    }
}

pub struct Inner {
    pub cfg: Config,
    pub db: Mutex<rusqlite::Connection>,
    pub runner: runner::Runner,
    /// deploy, restart, stop and delete of apps run one at a time
    pub app_lock: tokio::sync::Mutex<()>,
    /// one deploy (or delete) per app name at a time; the long build, test and health check of a deploy
    /// hold only this, the global `app_lock` is taken for the short checks and the switch (ORCH-3797)
    pub app_names: Mutex<std::collections::HashMap<String, Arc<tokio::sync::Mutex<()>>>>,
    /// workspaces with an app deploy queued or running: one at a time each (a second one answers 429)
    pub deploys: Mutex<std::collections::HashSet<String>>,
    /// apps somebody stopped since their last deploy began or their last restart: a deploy that was under way
    /// does not start them again (ORCH-5027). Read and written under `app_lock`
    pub stopped: Mutex<std::collections::HashSet<String>>,
    /// upload bodies held in memory now, over all workspaces (`cfg.uploads_at_once` turns; ORCH-4008)
    pub uploads: Arc<tokio::sync::Semaphore>,
    /// per workspace: uploads being read now (at most `cfg.uploads_per_workspace`)
    pub uploading: Mutex<std::collections::HashMap<String, usize>>,
    /// plain files coming in now, over all workspaces: long uploads that hold no memory never take `uploads` turns
    pub raw_uploads: Arc<tokio::sync::Semaphore>,
    /// per workspace: (files, bytes) of plain files on their way in, counted against its quota
    pub raw_reserved: Mutex<rawfiles::Reserved>,
    /// per workspace: when it stored its last new own-domain names (`domains::set`, at most a few an hour)
    pub domain_names: Mutex<std::collections::HashMap<String, Vec<i64>>>,
    pub http: Http,
    /// chat preview cards drawn so far
    pub cards: card::Cards,
    /// key for private-app capability paths (`/a/<name>/~<cap>/`)
    pub app_key: [u8; 32],
    pub sleep: SleepState,
    /// apps the operator keeps awake or backs up (ORCH-5269)
    pub care: backup::Care,
    /// Tests only: the DNS answers `domains` gets instead of asking the system's resolvers (a name not in
    /// the table has no entry). None in a running server.
    pub dns_fixed: Mutex<Option<domains::FixedDns>>,
    /// The S3 store for big files (ORCH-4026); None = everything stays on the publish disk (today's behaviour).
    pub s3: Option<s3::Store>,
    /// Wakes the big-files mover (`bigfiles::nudge`).
    pub s3_nudge: tokio::sync::Notify,
    /// The last leftover check of the store (objects publish no longer knows), for the admin page.
    pub s3_leftovers: Mutex<Option<serde_json::Value>>,
    /// Per static app: (files, bytes) in its code folder, counted by the mover's last pass (for `storage`).
    pub s3_local: Mutex<std::collections::HashMap<String, (u64, u64)>>,
}

pub type State = Arc<Inner>;

/// Opens the database and folders under `cfg.data_dir`.
pub fn new_state(cfg: Config) -> std::io::Result<State> {
    runner::set_instance(&cfg.data_dir);
    for d in ["files", "logs"] {
        std::fs::create_dir_all(cfg.data_dir.join(d))?;
    }
    std::fs::create_dir_all(&cfg.apps_dir)?;
    files::remove_parts(&cfg.blobs_dir());
    runner::set_roots(&[&cfg.data_dir, &cfg.apps_dir]);
    let db_file = cfg.data_dir.join("publish.db");
    // before open() adds anything: a newer program's file stays as it is
    if db_file.exists() {
        let seen = rusqlite::Connection::open(&db_file)
            .map_err(|e| std::io::Error::other(db::start_error(e)))?;
        db::check_schema(&seen).map_err(std::io::Error::other)?;
    }
    let conn = db::open(&db_file).map_err(|e| std::io::Error::other(db::start_error(e)))?;
    let http = hyper_util::client::legacy::Client::builder(hyper_util::rt::TokioExecutor::new())
        .build_http();
    let app_key = util::load_or_create_key(&cfg.data_dir.join("app-cap.key"))?;
    // files already in S3 need the store: without its settings they could not be served (fail closed)
    let in_s3 = db::s3_count(&conn).unwrap_or(0);
    if cfg.s3.is_none() && in_s3 > 0 {
        return Err(std::io::Error::other(format!(
            "{in_s3} files are stored in S3, but the S3 settings (ORCH_PUBLISH_S3_*) are empty. Set them again."
        )));
    }
    // the pointers name objects below one bucket and prefix: another place would leave every moved file without
    // its object, so the start stops while files are there (an empty table takes the new place)
    if let Some(c) = &cfg.s3 {
        let place = format!("{}/{}", c.bucket, c.prefix);
        match db::s3_meta_get(&conn, "place").map_err(std::io::Error::other)? {
            Some(p) if p != place && in_s3 > 0 => {
                return Err(std::io::Error::other(format!(
                    "{in_s3} files are stored in S3 under '{p}', but ORCH_PUBLISH_S3_BUCKET and ORCH_PUBLISH_S3_PREFIX now name '{place}'. Set them back, or move the objects first."
                )));
            }
            Some(p) if p == place => {}
            _ => db::s3_meta_set(&conn, "place", &place).map_err(std::io::Error::other)?,
        }
    }
    let s3 = match &cfg.s3 {
        Some(c) => Some(s3::Store::new(c.clone()).map_err(std::io::Error::other)?),
        None => None,
    };
    db::write_schema(&conn).map_err(|e| std::io::Error::other(db::start_error(e)))?;
    let turns = cfg.uploads_at_once.max(1);
    Ok(Arc::new(Inner {
        cfg,
        db: Mutex::new(conn),
        runner: runner::Runner::default(),
        app_lock: tokio::sync::Mutex::new(()),
        app_names: Mutex::new(Default::default()),
        stopped: Mutex::new(Default::default()),
        deploys: Mutex::new(Default::default()),
        uploads: Arc::new(tokio::sync::Semaphore::new(turns)),
        uploading: Mutex::new(Default::default()),
        raw_uploads: Arc::new(tokio::sync::Semaphore::new(rawfiles::AT_ONCE)),
        raw_reserved: Mutex::new(Default::default()),
        domain_names: Mutex::new(Default::default()),
        http,
        cards: Default::default(),
        app_key,
        sleep: SleepState::new(),
        care: Default::default(),
        dns_fixed: Mutex::new(None),
        s3,
        s3_nudge: tokio::sync::Notify::new(),
        s3_leftovers: Mutex::new(None),
        s3_local: Mutex::new(Default::default()),
    }))
}

/// Public listener: workspace API, /f/, /a/, onboarding scripts, /health.
pub fn public_router(st: State) -> Router {
    let big = axum::extract::DefaultBodyLimit::disable();
    Router::new()
        .route("/", get(web::root))
        .route("/health", get(|| async { crate::util::health_text() }))
        .route("/v1/whoami", get(api::whoami))
        .route("/v1/me", axum::routing::patch(api::me_patch))
        .route(
            "/v1/files",
            post(api::files_post).get(api::files_list).layer(big),
        )
        .route("/v1/files/raw", post(rawfiles::post).layer(big))
        .route(
            "/v1/files/:id",
            axum::routing::delete(api::files_delete)
                .patch(api::files_patch)
                .put(axum::handler::Handler::layer(api::files_put, big)),
        )
        .route(
            "/v1/files/:id/preview",
            axum::routing::put(preview::put).delete(preview::delete),
        )
        .route("/v1/preview-frame", get(preview::frame))
        .route("/v1/apps", get(api::apps_list))
        .route(
            "/v1/apps/:name",
            axum::routing::put(api::apps_put)
                .patch(api::apps_patch)
                .delete(api::apps_delete)
                .layer(big),
        )
        .route(
            "/v1/apps/:name/env",
            get(api::apps_env_get).patch(api::apps_env_patch),
        )
        .route(
            "/v1/apps/:name/domain",
            axum::routing::put(api::apps_domain_put).delete(api::apps_domain_delete),
        )
        .route("/v1/apps/:name/domain/check", post(api::apps_domain_check))
        .route("/_/ask-domain", get(domains::ask))
        .route("/v1/apps/:name/restart", post(api::apps_restart))
        .route("/v1/apps/:name/stop", post(api::apps_stop))
        .route("/f/worker.js", get(web::worker_js))
        .route("/f/:id", get(files::page))
        .route("/f/:id/blob", get(files::blob))
        .route("/f/:id/meta", get(files::meta))
        .route("/f/:id/card.png", get(preview::card_png))
        .route("/f/:id/preview.jpg", get(preview::preview_jpg))
        .route("/d/:id/:name", get(rawfiles::download))
        .route("/_/link-ended.png", get(preview::ended_png))
        .route("/a/:name", any(apps::serve_root))
        .route("/a/:name/", any(apps::serve_root))
        .route("/a/:name/*rest", any(apps::serve))
        .route("/onboarding.sh", get(web::onboarding_sh))
        .route("/onboarding.ps1", get(web::onboarding_ps1))
        .route("/_/file.js", get(web::file_js))
        .route("/_/look.js", get(web::look_js))
        .route("/_/look-data.js", get(web::look_data_js))
        .route("/_/style.css", get(web::style_css))
        .route("/_/frame.html", get(web::frame_html))
        .route("/_/frame.js", get(web::frame_js))
        .route("/_/favicon.svg", get(web::favicon_svg))
        .route("/_/apple-touch-icon.png", get(web::touch_icon))
        .fallback(web::not_found)
        .layer(axum::middleware::from_fn_with_state(
            st.clone(),
            app_host_route,
        ))
        .with_state(st)
}

/// A request for an app's own host name (the operator's ORCH-2646 list, or a domain the app's workspace set,
/// ORCH-3268) goes to that app only: nothing of publish itself (API, files, admin assets) answers on it.
async fn app_host_route(
    axum::extract::State(st): axum::extract::State<State>,
    req: axum::extract::Request,
    next: axum::middleware::Next,
) -> axum::response::Response {
    // a Host that is there but not plain text is not "no Host": `_` fails the name check (closed)
    let host = match req.headers().get(axum::http::header::HOST) {
        Some(h) => h.to_str().unwrap_or("_"),
        None => req.uri().host().unwrap_or(""),
    };
    // the preview frame's own address answers only the frame page (ORCH-4147)
    if st.cfg.is_frame_host(host) {
        let page = web::frame_host(&st, &req);
        drop(req);
        return match page {
            Some(r) => r,
            None => web::not_found().await,
        };
    }
    // a name below the frame address (also a workspace's own domain set before the frame address) answers nothing
    if st.cfg.is_near_frame_host(host) {
        return apps::not_here(&st);
    }
    if let Some(ah) = st.cfg.app_host(host).cloned() {
        return apps::serve_host(st, ah, Listener::Public, req).await;
    }
    match domains::route(&st, host) {
        domains::Route::App(ah) => apps::serve_host(st, ah, Listener::Public, req).await,
        domains::Route::Closed => apps::not_here(&st),
        domains::Route::Publish => next.run(req).await,
    }
}

/// Which listener a request came in on (set as a request extension by the router).
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Listener {
    Public,
    Private,
}

/// Private-network listener: only `/a/<name>/...` of apps with `reach = "private"`, the page assets and /health.
pub fn private_router(st: State) -> Router {
    Router::new()
        .route("/health", get(|| async { crate::util::health_text() }))
        .route("/a/:name", any(apps::serve_root))
        .route("/a/:name/", any(apps::serve_root))
        .route("/a/:name/*rest", any(apps::serve))
        .route("/_/style.css", get(web::style_css))
        .route("/_/favicon.svg", get(web::favicon_svg))
        .route("/_/apple-touch-icon.png", get(web::touch_icon))
        .fallback(web::not_found)
        .layer(axum::middleware::from_fn_with_state(st.clone(), host_guard))
        .layer(axum::Extension(Listener::Private))
        .with_state(st)
}

/// DNS rebinding guard: the private listener answers only requests whose Host is its own address
/// (`/health` excepted); anything else gets the usual 404. A host name the operator gave an app
/// (ORCH_PUBLISH_APP_HOSTS) goes to that app only, when its reach is private (ORCH-4443).
async fn host_guard(
    axum::extract::State(st): axum::extract::State<State>,
    req: axum::extract::Request,
    next: axum::middleware::Next,
) -> axum::response::Response {
    if let Some(ah) = req
        .headers()
        .get(axum::http::header::HOST)
        .and_then(|h| h.to_str().ok())
        .and_then(|h| st.cfg.app_host(h))
        .cloned()
    {
        return apps::serve_host(st, ah, Listener::Private, req).await;
    }
    if req.uri().path() != "/health" {
        let want = st.cfg.private_authority();
        let got = req
            .headers()
            .get(axum::http::header::HOST)
            .and_then(|h| h.to_str().ok())
            .map(|h| config::split_authority(h, want.as_ref().map_or(80, |w| w.1)));
        if want.is_none() || got != want {
            return web::not_found().await;
        }
    }
    next.run(req).await
}

/// Admin listener (private network only).
pub fn admin_router(st: State) -> Router {
    admin::router(st)
}

/// Re-starts apps that were running before a restart of the server, and runs the hourly sweep.
pub fn start_background(st: State) {
    let s = st.clone();
    tokio::spawn(async move {
        apps::finish_deletes(&s).await;
        // a workspace delete cut off by the restart is finished first, so its apps are not started again
        sweep::purge_orphans(&s).await;
        apps::resume_all(&s).await;
        // apps that must stay awake start now, and again whenever they end by themselves
        loop {
            apps::keep_awake(&s).await;
            tokio::time::sleep(std::time::Duration::from_secs(
                s.cfg.sleep_sweep_secs.max(1),
            ))
            .await;
        }
    });
    let s = st.clone();
    tokio::spawn(async move {
        backup::clean_start(&s);
        loop {
            // a while after the start: the server and its apps come up first
            tokio::time::sleep(std::time::Duration::from_secs(600)).await;
            backup::tick(&s).await;
        }
    });
    if st.cfg.idle_secs > 0 {
        let s = st.clone();
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(std::time::Duration::from_secs(s.cfg.sleep_sweep_secs)).await;
                apps::sleep_sweep(&s).await;
            }
        });
    }
    if st.s3.is_some() {
        tokio::spawn(bigfiles::run(st.clone()));
    }
    tokio::spawn(async move {
        loop {
            tokio::time::sleep(std::time::Duration::from_secs(3600)).await;
            sweep::sweep(&st).await;
        }
    });
}

/// Call once before any request is served: removes what a restart mid-work left on disk, and says so.
pub async fn sweep_leftovers_at_start(st: &State) {
    let (count, bytes) = sweep::leftovers_at_start(st, std::time::SystemTime::now()).await;
    if count > 0 {
        tracing::info!("removed {count} leftover folders and files ({bytes} bytes)");
    }
}

/// Call before the listeners bind (container mode: removes leftover containers of this instance).
pub async fn sweep_containers_at_start(st: &State) {
    apps::startup_sweep(st).await;
}
