pub mod admin;
pub mod api;
pub mod auth;
pub mod cli;
pub mod crypto;
pub mod error;
pub mod fanout;
pub mod fed;
pub mod fedwire;
pub mod feed;
pub mod gateways;
pub mod groups;
pub mod idle;
pub mod listen;
pub mod look;
pub mod mac;
pub mod macsig;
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

use std::time::Duration;

/// Delete messages and blobs older than 90 days, now and then.
pub fn spawn_purge(app: state::AppState) {
    tokio::spawn(async move {
        loop {
            // ORCH-3730: old messages go in small batches, the lock given back between them, so a big backlog
            // never stalls every request; the rest of the purge then runs once.
            let at = util::now();
            let mut batched = 0;
            loop {
                let a = app.clone();
                let n = tokio::task::spawn_blocking(move || {
                    store::purge_batch(&a.db.lock().unwrap(), at)
                })
                .await;
                match n {
                    Ok(Ok(n)) => {
                        batched += n;
                        if n < store::PURGE_BATCH {
                            break;
                        }
                    }
                    Ok(Err(e)) => {
                        tracing::warn!("purge failed: {e}");
                        break;
                    }
                    Err(_) => break,
                }
                tokio::time::sleep(Duration::from_millis(20)).await;
            }
            let a = app.clone();
            let _ = tokio::task::spawn_blocking(move || {
                let c = a.db.lock().unwrap();
                match store::purge(&c, &a.cfg.data_dir, at) {
                    Ok((m, b)) if batched + m + b > 0 => {
                        tracing::info!("purged {} messages, {b} blobs", batched + m)
                    }
                    Err(e) => tracing::warn!("purge failed: {e}"),
                    _ => {}
                }
                let _ = subs::purge(&c, at);
                let _ = subs_seen::purge(&c, at);
                let _ = feed::purge(&c);
                signin::purge(&c, at);
                places::purge(&c, at);
                let gone = mac::purge(&c, at);
                for id in gone {
                    let _ = std::fs::remove_file(mac::blob_dir(&a).join(id));
                }
            })
            .await;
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
