pub mod admin;
pub mod api;
pub mod auth;
pub mod cli;
pub mod crypto;
pub mod error;
pub mod fanout;
pub mod feed;
pub mod groups;
pub mod idle;
pub mod listen;
pub mod look;
pub mod msgsig;
pub mod msgv2;
pub mod msgv2_api;
pub mod onboarding;
pub mod phone;
pub mod phonegate;
pub mod phonekeys;
pub mod pins;
pub mod problems;
pub mod push;
pub mod partners;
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
pub mod transcribe;
pub mod update;
pub mod util;
pub mod webhook_proof;
pub mod webhooks;
pub mod wipe;

use std::time::Duration;

/// Delete messages and blobs older than 90 days, now and then.
pub fn spawn_purge(app: state::AppState) {
    tokio::spawn(async move {
        loop {
            {
                let c = app.db.lock().unwrap();
                match store::purge(&c, &app.cfg.data_dir, util::now()) {
                    Ok((m, b)) if m + b > 0 => tracing::info!("purged {m} messages, {b} blobs"),
                    Err(e) => tracing::warn!("purge failed: {e}"),
                    _ => {}
                }
                let _ = subs::purge(&c, util::now());
                let _ = feed::purge(&c);
                signin::purge(&c, util::now());
            }
            speech::purge(&app.cfg.data_dir, util::now(), store::RETENTION_SECS);
            tokio::time::sleep(Duration::from_secs(3600)).await;
        }
    });
}
