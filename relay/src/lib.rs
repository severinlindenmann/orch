pub mod admin;
pub mod api;
pub mod auth;
pub mod cli;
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

use std::time::Duration;

/// Delete messages and blobs older than 90 days, now and then.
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
                    store::purge_batch(&a.db.lock().unwrap(), &a.key, at)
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
                match store::purge(&c, &a.key, &a.cfg.data_dir, at) {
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
            tokio::time::sleep(Duration::from_secs(3600)).await;
        }
    });
}
