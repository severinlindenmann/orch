pub mod admin;
pub mod api;
pub mod auth;
pub mod cli;
pub mod connect;
pub mod crypto;
pub mod error;
pub mod fanout;
pub mod fed;
pub mod fedlinks;
pub mod fedwire;
pub mod feed;
pub mod gateways;
pub mod groups;
pub mod idle;
pub mod listen;
pub mod livewords;
pub mod look;
pub mod mac;
pub mod macsig;
pub mod mcpauth;
pub mod mcpcall;
pub mod mcpclient;
pub mod mcpnet;
pub mod mcpreturn;
pub mod mcpshared;
pub mod mcptools;
pub mod mcpwire;
pub mod msgsig;
pub mod msgv2;
pub mod msgv2_api;
pub mod news;
pub mod onboarding;
pub mod packed;
pub mod partners;
pub mod phone;
pub mod phonegate;
pub mod phonekeys;
pub mod phonesignin;
pub mod phonespaces;
pub mod pins;
pub mod places;
pub mod problems;
pub mod push;
pub mod pushtimes;
pub mod reach;
pub mod relaycard;
pub mod rules;
pub mod shared;
pub mod signgate;
pub mod signin;
pub mod signin_oidc;
pub mod signin_pages;
pub mod signkeys;
pub mod speech;
pub mod state;
pub mod store;
pub mod subs;
pub mod subs_push;
pub mod subs_seen;
pub mod transcribe;
pub mod update;
pub mod util;
pub mod webapp;
pub mod webhook_proof;
pub mod webhooks;
pub mod webpush;
pub mod wipe;
pub mod wslimits;

use std::time::{Duration, Instant};

/// A purge piece that held the database lock longer than this is named in the log (ORCH-5031).
pub const PURGE_HOLD_WARN: Duration = Duration::from_millis(250);

/// What one purge run did: rows deleted, how often it took the database lock, and the longest it held it.
#[derive(Debug, Default)]
pub struct PurgeRun {
    pub messages: usize,
    pub blobs: usize,
    pub holds: usize,
    pub longest_hold: Duration,
}

/// One purge run in small pieces (ORCH-3730, ORCH-5031): the database lock is taken for each piece on its own and
/// given back for `pause` in between, so the requests that wait for it get their turn. Blocking: call it from
/// `spawn_blocking`.
pub fn purge_run(app: &state::AppState, at: i64, pause: Duration) -> PurgeRun {
    let run = std::cell::RefCell::new(PurgeRun::default());
    let hold = |piece: &dyn Fn(&rusqlite::Connection) -> rusqlite::Result<usize>| {
        let c = app.db.lock().unwrap();
        let t = Instant::now();
        let r = piece(&c);
        drop(c);
        let held = t.elapsed();
        let mut run = run.borrow_mut();
        run.holds += 1;
        run.longest_hold = run.longest_hold.max(held);
        drop(run);
        std::thread::sleep(pause);
        r
    };
    match store::purge_each(hold, &app.key, &app.cfg.data_dir, at) {
        Ok((m, b)) => {
            let mut run = run.borrow_mut();
            (run.messages, run.blobs) = (m, b);
        }
        Err(e) => tracing::warn!("purge failed: {e}"),
    }
    // the log of shared MCP servers, some at a time (mcpcall.rs)
    while hold(&|c| mcpcall::purge(c, at, store::PURGE_BATCH))
        .is_ok_and(|n| n == store::PURGE_BATCH)
    {}
    let _ = hold(&|c| subs::purge(c, at));
    let _ = hold(&|c| subs_seen::purge(c, at));
    let _ = hold(&|c| feed::purge(c));
    let _ = hold(&|c| news::purge(c));
    let _ = hold(&|c| pushtimes::purge(c));
    app.live_words.purge();
    let _ = hold(&|c| {
        signin::purge(c, at);
        places::purge(c, at);
        Ok(0)
    });
    let gone = std::cell::RefCell::new(Vec::new());
    let _ = hold(&|c| {
        reach::purge(c, at);
        *gone.borrow_mut() = mac::purge(c, at);
        Ok(0)
    });
    let dir = mac::blob_dir(app);
    let mut gone = gone.into_inner();
    let stray = std::cell::RefCell::new(Vec::new());
    let _ = hold(&|c| {
        *stray.borrow_mut() = mac::stray_files(c, &dir, at);
        Ok(0)
    });
    gone.extend(stray.into_inner());
    for id in gone {
        let _ = std::fs::remove_file(dir.join(id));
    }
    run.into_inner()
}

/// How long a stop waits for requests and pushes under way (ORCH-5032). No setting.
pub const DRAIN: Duration = Duration::from_secs(10);

/// Serves the public and the admin listener until `stop` ends. Then no new connection is taken, streams and long
/// waits end, and requests and pushes under way get `DRAIN` to finish. What the background loops have not sent yet
/// stays in its table and goes out after the start.
pub async fn serve(
    pl: tokio::net::TcpListener,
    al: tokio::net::TcpListener,
    app: state::AppState,
    stop: impl std::future::Future<Output = ()>,
) -> Result<(), String> {
    use std::future::IntoFuture;
    // the peer address feeds the sign-in limits per client address (signin_pages::client_addr)
    let public = axum::serve(
        pl,
        api::router(app.clone()).into_make_service_with_connect_info::<std::net::SocketAddr>(),
    )
    .with_graceful_shutdown(app.stopping())
    .into_future();
    let admin = axum::serve(al, admin::router(app.clone()))
        .with_graceful_shutdown(app.stopping())
        .into_future();
    let servers = async { tokio::try_join!(public, admin) };
    tokio::pin!(servers, stop);
    tokio::select! {
        r = &mut servers => return r.map(drop).map_err(|e| e.to_string()),
        _ = &mut stop => {}
    }
    app.stop.send_replace(true);
    let drain = async {
        let _ = (&mut servers).await;
        while app.pushes_out.load(std::sync::atomic::Ordering::SeqCst) > 0 {
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    };
    if tokio::time::timeout(DRAIN, drain).await.is_err() {
        tracing::warn!("still busy after {} s, stopping anyway", DRAIN.as_secs());
    }
    Ok(())
}

/// A file this young may belong to an upload that is about to store its row.
const LEFTOVER_AFTER: Duration = Duration::from_secs(86400);

/// Removes files no row names: a restart between writing a file and storing its row leaves one behind, and the
/// purge lists files from the database, so it never finds it (ORCH-5032). Only plain files older than a day
/// (ORCH-5033); a lookup that fails keeps the file and is logged. Returns how many went and their bytes.
pub fn sweep_leftover_files(app: &state::App, now: std::time::SystemTime) -> (usize, u64) {
    let folders = [
        (
            app.cfg.data_dir.join("blobs"),
            "SELECT EXISTS(SELECT 1 FROM blobs WHERE id=?1)",
        ),
        (
            app.cfg.data_dir.join("mac-blobs"),
            "SELECT EXISTS(SELECT 1 FROM mac_blobs WHERE id=?1)",
        ),
    ];
    let (mut files, mut bytes) = (0, 0);
    for (dir, named) in folders {
        let entries = match std::fs::read_dir(&dir) {
            Ok(entries) => entries,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue, // no Mac has sent a file yet
            Err(e) => {
                tracing::warn!("purge of lost upload files failed: {e}");
                continue;
            }
        };
        for entry in entries.flatten() {
            // of the entry itself: a link is never followed
            let Ok(meta) = entry.metadata() else { continue };
            let old = meta
                .modified()
                .ok()
                .and_then(|m| now.duration_since(m).ok())
                .is_some_and(|age| age > LEFTOVER_AFTER);
            let Some(name) = entry.file_name().to_str().map(str::to_string) else {
                continue;
            };
            if !meta.is_file() || !old {
                continue;
            }
            let has_row = app
                .db
                .lock()
                .unwrap()
                .query_row(named, [&name], |r| r.get::<_, bool>(0));
            match has_row {
                Ok(true) => {}
                Ok(false) => match std::fs::remove_file(entry.path()) {
                    Ok(()) => {
                        files += 1;
                        bytes += meta.len();
                    }
                    Err(e) => tracing::warn!("lost upload file {name} not deleted: {e}"),
                },
                Err(e) => tracing::warn!("purge of lost upload file {name} failed: {e}"),
            }
        }
    }
    (files, bytes)
}

/// Delete messages and blobs older than 90 days, now and then.
pub fn spawn_purge(app: state::AppState) {
    tokio::spawn(async move {
        loop {
            let a = app.clone();
            let run = tokio::task::spawn_blocking(move || {
                purge_run(&a, util::now(), Duration::from_millis(20))
            })
            .await;
            if let Ok(run) = run {
                let ms = run.longest_hold.as_millis();
                if run.messages + run.blobs > 0 {
                    tracing::info!(
                        "purged {} messages, {} blobs; longest lock hold {ms} ms",
                        run.messages,
                        run.blobs
                    );
                }
                if run.longest_hold > PURGE_HOLD_WARN {
                    tracing::warn!("a purge piece held the database lock for {ms} ms");
                }
            }
            speech::purge(&app.cfg.data_dir, util::now(), store::RETENTION_SECS);
            let a = app.clone();
            let _ = tokio::task::spawn_blocking(move || {
                let (files, bytes) = sweep_leftover_files(&a, std::time::SystemTime::now());
                if files > 0 {
                    tracing::info!("removed {files} files without a row ({bytes} bytes)");
                }
            })
            .await;
            tokio::time::sleep(Duration::from_secs(3600)).await;
        }
    });
}
