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
pub mod look;
pub mod mac;
pub mod macsig;
pub mod mcpclient;
pub mod mcpreturn;
pub mod msgsig;
pub mod msgv2;
pub mod msgv2_api;
pub mod onboarding;
pub mod partners;
pub mod phone;
pub mod phonegate;
pub mod phonekeys;
pub mod pins;
pub mod places;
pub mod problems;
pub mod push;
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
    let _ = hold(&|c| subs::purge(c, at));
    let _ = hold(&|c| subs_seen::purge(c, at));
    let _ = hold(&|c| feed::purge(c));
    let _ = hold(&|c| {
        signin::purge(c, at);
        places::purge(c, at);
        Ok(0)
    });
    let gone = std::cell::RefCell::new(Vec::new());
    let _ = hold(&|c| {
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
                match store::purge_lost_files(&a.db, &a.cfg.data_dir, util::now()) {
                    Ok(0) => {}
                    Ok(n) => tracing::info!("purged {n} upload files that no row names"),
                    Err(e) => tracing::warn!("purge of lost upload files failed: {e}"),
                }
            })
            .await;
            tokio::time::sleep(Duration::from_secs(3600)).await;
        }
    });
}
