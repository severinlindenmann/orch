//! What one workspace may send, store and download (ORCH-4843), so a single sign-in cannot fill the disk or the
//! memory for everybody. A refused message stays in the workspace's outbox and goes out later (429 and 507 are
//! both "try again" for the client).
use crate::error::*;
use crate::state::AppState;
use crate::util::now;
use axum::body::{Body, Bytes};
use axum::http::StatusCode;
use rusqlite::{params, Connection};
use std::sync::atomic::Ordering::Relaxed;
use std::sync::Arc;
use tokio::sync::{OwnedSemaphorePermit, Semaphore};

/// Messages and file uploads together, per workspace and minute (`ORCH_RELAY_SENDS_PER_MINUTE`).
pub const SENDS_PER_MINUTE: u32 = 600;
/// Live files of one workspace (`ORCH_RELAY_FILES_GB_PER_WORKSPACE`).
pub const FILES_GB: u64 = 10;
/// Live message bodies of one workspace (`ORCH_RELAY_MESSAGES_GB_PER_WORKSPACE`). Its own cap: a workspace whose
/// files are full can still send text.
pub const MESSAGES_GB: u64 = 2;
/// File downloads of one workspace held in memory at the same time; a further one waits, then gets 429.
pub const DOWNLOADS_AT_ONCE: usize = 4;
/// The piece size a download is handed out in, so its slot is held until the client has taken the file.
const CHUNK: usize = 64 * 1024;

static SENDS: std::sync::OnceLock<crate::partners::Minutes> = std::sync::OnceLock::new();

/// A number from the environment; unset, unreadable or 0 means the default.
pub(crate) fn env_num(name: &str, default: u64) -> u64 {
    std::env::var(name)
        .ok()
        .and_then(|v| v.trim().parse::<u64>().ok())
        .filter(|n| *n > 0)
        .unwrap_or(default)
}

/// Count one message or upload of `ws`; over the minute's limit → 429.
pub(crate) fn count_send(app: &AppState, ws: &str) -> Res<()> {
    let limit = app.sends_per_minute.load(Relaxed);
    if crate::partners::window(&SENDS, &app.cfg.public_url, ws, 1, limit) {
        return Ok(());
    }
    Err(ApiError {
        status: StatusCode::TOO_MANY_REQUESTS,
        code: "rate_limited",
        message: "Too many messages and files at once. Try again in a minute.".into(),
    })
}

fn full(message: &str) -> ApiError {
    ApiError {
        status: StatusCode::INSUFFICIENT_STORAGE,
        code: "insufficient_storage",
        message: message.into(),
    }
}

/// Room for `add` more bytes of files of `ws`.
pub(crate) fn files_room(app: &AppState, c: &Connection, ws: &str, add: u64) -> Res<()> {
    let used: i64 = c.query_row(
        "SELECT COALESCE(SUM(size),0) FROM blobs WHERE uploader=?1",
        params![ws],
        |r| r.get(0),
    )?;
    if (used as u64).saturating_add(add) > app.files_store_max.load(Relaxed) {
        return Err(full(
            "This workspace's file space on the relay is full. Files leave it after 90 days.",
        ));
    }
    Ok(())
}

/// How long a workspace's message total is kept before the database is asked again.
const SUM_KEPT: i64 = 600;

/// Room for another message of `ws`. Adding up every stored message on every send would be slow, so the total is
/// kept here, grows by `messages_stored` and is read from the database again every `SUM_KEPT` (which also sees
/// what was purged).
pub(crate) fn messages_room(app: &AppState, c: &Connection, ws: &str) -> Res<()> {
    let mut kept = app.message_bytes.lock().unwrap_or_else(|e| e.into_inner());
    let at = now();
    let used = match kept.get(ws) {
        Some(e) if at - e.0 < SUM_KEPT => e.1,
        _ => {
            let used: i64 = c.query_row(
                "SELECT COALESCE(SUM(length(payload)),0) FROM messages WHERE from_addr=?1",
                params![ws],
                |r| r.get(0),
            )?;
            kept.insert(ws.to_string(), (at, used as u64));
            used as u64
        }
    };
    if used >= app.messages_store_max.load(Relaxed) {
        return Err(full(
            "This workspace's message space on the relay is full. Messages leave it after 90 days.",
        ));
    }
    Ok(())
}

/// A message of `ws` was stored: a refused call or a duplicate never counts.
pub(crate) fn messages_stored(app: &AppState, ws: &str, bytes: u64) {
    let mut kept = app.message_bytes.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(e) = kept.get_mut(ws) {
        e.1 = e.1.saturating_add(bytes);
    }
}

/// One of `ws`'s download slots; held until the answer's body is gone.
pub(crate) async fn download_slot(app: &AppState, ws: &str) -> Res<OwnedSemaphorePermit> {
    let slots = app
        .downloads
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .entry(ws.to_string())
        .or_insert_with(|| Arc::new(Semaphore::new(DOWNLOADS_AT_ONCE)))
        .clone();
    tokio::time::timeout(app.upload_wait(), slots.acquire_owned())
        .await
        .map_err(|_| ApiError {
            status: StatusCode::TOO_MANY_REQUESTS,
            code: "rate_limited",
            message: "Too many downloads at once. Try again when one has finished.".into(),
        })?
        .map_err(internal)
}

/// `plain` handed out piece by piece; `slot` is given back after the last piece or when the client goes away.
pub(crate) fn held_body(plain: Vec<u8>, slot: OwnedSemaphorePermit) -> Body {
    Body::from_stream(futures_util::stream::unfold(
        (Bytes::from(plain), slot),
        |(mut rest, slot)| async move {
            if rest.is_empty() {
                return None;
            }
            let chunk = rest.split_to(rest.len().min(CHUNK));
            Some((Ok::<_, std::convert::Infallible>(chunk), (rest, slot)))
        },
    ))
}
