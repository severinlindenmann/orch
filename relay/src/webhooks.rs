//! Webhooks: created by workspaces, called by the outside world, delivered as `webhook` messages.
use crate::error::*;
use crate::state::{AppState, WebhookLimit};
use crate::store;
use crate::util::*;
use crate::webhook_proof::verify_call;
use crate::{api::parse_body, auth};
use axum::body::Bytes;
use axum::extract::{Path, Query, State};
use axum::http::{header, HeaderMap, Method, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use rusqlite::{params, OptionalExtension};
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::sync::atomic::Ordering::Relaxed;

const MAX_PAYLOAD: usize = 1024 * 1024;

/// Columns and the replay table for verified webhooks (message-standard.md §5.8). Older databases get them too.
pub fn init(c: &rusqlite::Connection) -> rusqlite::Result<()> {
    crate::store::add_column(c, "webhooks", "verify TEXT")?;
    crate::store::add_column(c, "webhooks", "secret BLOB")?;
    crate::store::add_column(c, "webhooks", "inbox INTEGER NOT NULL DEFAULT 0")?;
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS webhook_seen(webhook TEXT NOT NULL, mark TEXT NOT NULL, at INTEGER NOT NULL,
            PRIMARY KEY(webhook, mark));
         CREATE TABLE IF NOT EXISTS webhook_blobs(blob_id TEXT NOT NULL, msg_id TEXT NOT NULL, PRIMARY KEY(blob_id, msg_id));",
    )?;
    // when the workspace fetched the file (ORCH-5466). Files acked before the relay kept this count as fetched now.
    if crate::store::add_column(c, "webhook_blobs", "fetched_at INTEGER")? {
        c.execute(
            "UPDATE webhook_blobs SET fetched_at=?1 WHERE msg_id IN (SELECT id FROM messages WHERE acked_at IS NOT NULL)",
            [now()],
        )?;
    }
    Ok(())
}

pub async fn create(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let v = parse_body(&body)?;
    let mode = v["mode"].as_str().unwrap_or("");
    if mode != "once" && mode != "permanent" {
        return Err(invalid("`mode` must be once or permanent."));
    }
    let ticket = v["ticket"].as_str();
    if let Some(t) = ticket {
        let ok = t.len() >= 8
            && t.len() <= 18
            && t.starts_with("t_")
            && t[2..]
                .bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit());
        if !ok {
            return Err(invalid("`ticket` must look like t_7k3f9q."));
        }
    }
    // a service that proves its calls (message-standard.md §5.8): github gets a secret made here unless one is
    // given; stripe makes its own secret, which the workspace passes in
    let verify = match v.get("verify") {
        None | Some(Value::Null) => None,
        Some(x) => match x.as_str() {
            Some(k @ ("github" | "stripe")) => Some(k.to_string()),
            _ => return Err(invalid("`verify` must be github or stripe.")),
        },
    };
    let inbox = match v.get("inbox") {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(_) => return Err(invalid("`inbox` must be true or false.")),
    };
    if inbox && verify.is_some() {
        return Err(invalid("An Inbox address takes no verify."));
    }
    let given = match v.get("secret") {
        None | Some(Value::Null) => None,
        Some(x) => {
            let s = x.as_str().filter(|s| {
                (16..=200).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_graphic())
            });
            Some(
                s.ok_or_else(|| invalid("`secret` must be 16 to 200 visible characters."))?
                    .to_string(),
            )
        }
    };
    if given.is_some() && verify.is_none() {
        return Err(invalid("A `secret` needs `verify` (github or stripe)."));
    }
    if verify.as_deref() == Some("stripe") && given.is_none() {
        return Err(invalid(
            "Pass the secret Stripe shows for this endpoint as `secret`.",
        ));
    }
    let made =
        (verify.as_deref() == Some("github") && given.is_none()).then(|| rand_token("whs_", 24));
    let secret = given.clone().or(made.clone());
    let c = app.db.lock().unwrap();
    let me = auth::workspace(&c, &h)?;
    if inbox {
        let n: i64 = c.query_row(
            "SELECT COUNT(*) FROM webhooks WHERE workspace=?1 AND inbox=1",
            [&me],
            |r| r.get(0),
        )?;
        if n >= crate::state::INBOX_ADDRESSES_MAX {
            return Err(invalid(
                "A workspace can have at most 20 Inbox addresses. Delete one first: orch relay webhook delete <id>.",
            ));
        }
    } else {
        // a used `once` address takes no call any more, so it does not count
        let n: i64 = c.query_row(
            "SELECT COUNT(*) FROM webhooks WHERE workspace=?1 AND inbox=0 AND (mode='permanent' OR used=0)",
            [&me],
            |r| r.get(0),
        )?;
        if n >= crate::state::WEBHOOKS_MAX {
            return Err(invalid(
                "A workspace can have at most 200 webhooks. Delete one first: orch relay webhook delete <id>.",
            ));
        }
    }
    let id = rand_id("wh_", 10);
    let token = rand_token("whk_", 16);
    let sealed = secret
        .as_ref()
        .map(|s| crate::crypto::seal(&app.key, &format!("webhook-secret:{id}"), s.as_bytes()));
    c.execute(
        "INSERT INTO webhooks(id,workspace,mode,ticket,token_hash,created_at,verify,secret,inbox) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9)",
        params![id, me, mode, ticket, token_hash(&token), now(), verify, sealed, inbox],
    )?;
    let kind = if inbox { "inbox" } else { "webhook" };
    let url = format!("{}/{kind}/{id}?token={token}", app.cfg.public_url);
    let mut out = json!({"id": id, "url": url});
    if inbox {
        out["inbox"] = true.into();
    }
    if let Some(k) = &verify {
        out["verify"] = k.as_str().into();
    }
    if let Some(s) = made {
        out["secret"] = s.into(); // shown once, as the url
    }
    Ok((StatusCode::CREATED, Json(out)))
}

pub fn row_json(r: &rusqlite::Row, with_ws: bool) -> rusqlite::Result<Value> {
    let last: Option<i64> = r.get(5)?;
    let mut o = json!({"id": r.get::<_, String>(0)?, "mode": r.get::<_, String>(2)?,
        "ticket": r.get::<_, Option<String>>(3)?, "created_at": fmt_time(r.get(4)?),
        "last_call_at": last.map(fmt_time), "verify": r.get::<_, Option<String>>(6)?,
        "inbox": r.get::<_, i64>(7)? != 0});
    if with_ws {
        o["workspace"] = r.get::<_, String>(1)?.into();
    }
    Ok(o)
}

pub const COLS: &str = "id,workspace,mode,ticket,created_at,last_call_at,verify,inbox";

pub async fn list(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let me = auth::workspace(&c, &h)?;
    let items: Vec<Value> = c
        .prepare(&format!(
            "SELECT {COLS} FROM webhooks WHERE workspace=?1 ORDER BY created_at DESC, id"
        ))?
        .query_map([me], |r| row_json(r, false))?
        .collect::<Result<_, _>>()?;
    Ok(Json(json!({"items": items, "next": null})))
}

pub async fn remove(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<StatusCode> {
    let c = app.db.lock().unwrap();
    let me = auth::workspace(&c, &h)?;
    let n = c.execute(
        "DELETE FROM webhooks WHERE id=?1 AND workspace=?2",
        params![id, me],
    )?;
    if n == 0 {
        return Err(not_found("No such webhook."));
    }
    c.execute("DELETE FROM webhook_seen WHERE webhook=?1", [&id])?;
    Ok(StatusCode::NO_CONTENT)
}

/// GET/POST/PUT /webhook/<id>?token=whk_...
pub async fn call(
    State(app): State<AppState>,
    method: Method,
    Path(id): Path<String>,
    Query(q): Query<HashMap<String, String>>,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    // ORCH-4802: a HEAD only looks at the link (mail scanners, chat previews, uptime checks): it delivers
    // nothing and uses up no `once` address. Answered before anything is read, so it says nothing about
    // whether the address exists.
    if method == Method::HEAD {
        return StatusCode::NO_CONTENT.into_response();
    }
    match deliver(app, method, id, q, headers, body) {
        Ok(Ok(s)) => s.into_response(),
        Err(e) => e.into_response(),
        Ok(Err(limit)) => limited(limit),
    }
}

/// ORCH-2798: nothing is stored for an unlinked workspace, also not what the outside sends to its addresses. Said
/// only to a caller that has the address's token; the workspace is not named to the outside.
fn unlinked_address() -> ApiError {
    not_allowed(
        "The workspace of this address was unlinked from the relay after a long time without contact, so nothing is kept for it. Ask the relay admin to link it again.",
    )
}

/// 429 with `Retry-After` for a refused call.
fn limited(limit: WebhookLimit) -> Response {
    let (err, secs) = match limit {
        WebhookLimit::Calls(s) => (webhook_limited(false), s),
        WebhookLimit::CallsToday(s) => (webhook_inbox_calls_limited(), s),
        WebhookLimit::Bytes(s) => (webhook_limited(true), s),
    };
    let mut r = err.into_response();
    r.headers_mut().insert(header::RETRY_AFTER, secs.into());
    r
}

fn deliver(
    app: AppState,
    method: Method,
    id: String,
    mut q: HashMap<String, String>,
    headers: HeaderMap,
    body: Bytes,
) -> Res<Result<StatusCode, WebhookLimit>> {
    let token = q.remove("token").unwrap_or_default();
    if body.len() > MAX_PAYLOAD {
        return Err(too_large("The body can be at most 1 MB."));
    }
    let mut kept = Map::new();
    for (k, v) in headers.iter() {
        let k = k.as_str();
        if matches!(k, "x-github-event" | "x-github-delivery" | "user-agent")
            || k.starts_with("x-orch-")
        {
            kept.insert(k.to_string(), v.to_str().unwrap_or("").into());
        }
    }
    let content_type = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .to_string();
    // ORCH-4843: the kept headers and the query are stored too, so they count like the body
    let mut size = body.len() + content_type.len();
    size += q.iter().map(|(k, v)| k.len() + v.len()).sum::<usize>();
    size += kept
        .iter()
        .map(|(k, v)| k.len() + v.as_str().map_or(0, str::len))
        .sum::<usize>();
    let mut wh_body = json!({"webhook_id": id, "method": method.as_str(), "content_type": content_type,
        "headers": kept, "query": q, "payload": String::from_utf8_lossy(&body), "verified": false});

    let mut c = app.db.lock().unwrap();
    type Row = (
        String,
        String,
        Option<String>,
        String,
        Option<String>,
        Option<Vec<u8>>,
    );
    let row: Option<Row> = c
        .query_row(
            "SELECT workspace,mode,ticket,token_hash,verify,secret FROM webhooks WHERE id=?1 AND inbox=0",
            [&id],
            |r| {
                Ok((
                    r.get(0)?,
                    r.get(1)?,
                    r.get(2)?,
                    r.get(3)?,
                    r.get(4)?,
                    r.get(5)?,
                ))
            },
        )
        .optional()?;
    let Some((ws, mode, ticket, hash, verify, sealed)) = row else {
        return Err(not_found("No such webhook."));
    };
    if !ct_eq(&hash, &token_hash(&token)) {
        return Err(unauthorized());
    }
    if crate::idle::unlinked(&c, &ws) {
        return Err(unlinked_address());
    }
    // a verified webhook takes only calls the service proved, each once (message-standard.md §5.8)
    let mut mark = None;
    if let Some(kind) = verify.as_deref() {
        let secret = sealed
            .as_deref()
            .and_then(|b| crate::crypto::open(&app.key, &format!("webhook-secret:{id}"), b))
            .ok_or_else(|| internal("webhook secret does not open"))?;
        let m = verify_call(kind, &secret, &headers, &body, now()).map_err(bad_proof)?;
        let seen: bool = c.query_row(
            "SELECT EXISTS(SELECT 1 FROM webhook_seen WHERE webhook=?1 AND mark=?2)",
            params![id, m],
            |r| r.get(0),
        )?;
        if seen {
            return Err(bad_proof("This call was already delivered."));
        }
        wh_body["verified"] = true.into();
        wh_body["integration"] = kind.into();
        mark = Some(m);
    }
    // ORCH-3731: a `once` webhook already used answers 410 before it is counted (a retry loop sees "used", never
    // the rate limit, and a used one eats no budget).
    if mode != "permanent" {
        let used: bool = c.query_row("SELECT used=1 FROM webhooks WHERE id=?1", [&id], |r| {
            r.get(0)
        })?;
        if used {
            return Err(gone("This webhook was already used."));
        }
    }
    // Counted only after the token check and before anything is stored or a `once` webhook is used up.
    if let Err(limit) = app.webhook_admit(&id, size as u64, now()) {
        return Ok(Err(limit));
    }
    // One transaction: a `once` webhook is used up in the same step that stores the message.
    let tx = c.transaction()?;
    let n = tx.execute(
        "UPDATE webhooks SET last_call_at=?2, used=1 WHERE id=?1 AND (mode='permanent' OR used=0)",
        params![id, now()],
    )?;
    if n == 0 {
        return Err(gone("This webhook was already used."));
    }
    if let Some(m) = &mark {
        // remembered as long as messages are kept: a GitHub call carries no time, so its delivery id must stay known
        tx.execute(
            "DELETE FROM webhook_seen WHERE webhook=?1 AND at<?2",
            params![id, now() - store::RETENTION_SECS],
        )?;
        tx.execute(
            "INSERT INTO webhook_seen(webhook,mark,at) VALUES(?1,?2,?3)",
            params![id, m, now()],
        )?;
    }
    let from = format!("webhook:{id}");
    store::system_message(
        &tx,
        &app.key,
        &from,
        &ws,
        "webhook",
        ticket.as_deref(),
        None,
        wh_body,
    )?;
    let _ = mode;
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok(Ok(StatusCode::ACCEPTED))
}

/// The biggest file one Inbox call takes (25 MB).
pub const MAX_INBOX_FILE: usize = 25 * 1024 * 1024;

/// Characters never kept from outside text: control, bidi, zero-width, line and paragraph separators, soft hyphen
/// and tag characters.
fn unsafe_char(c: char) -> bool {
    c.is_control()
        || matches!(c as u32,
            0x00AD | 0x061C | 0x180E | 0x200B..=0x200F | 0x2028 | 0x2029 | 0x202A..=0x202E
            | 0x2060..=0x2064 | 0x2066..=0x2069 | 0xFEFF | 0xE0000..=0xE007F)
}

/// A file name from the outside, made safe: no control, bidi or zero-width characters, no `/`, `\\`, no leading
/// dots, at most 200 characters; `file` when nothing is left.
pub fn clean_file_name(raw: &str) -> String {
    let kept: String = raw
        .chars()
        .filter(|c| !unsafe_char(*c) && !matches!(c, '/' | '\\'))
        .collect();
    let kept = kept.trim().trim_start_matches('.').trim();
    let cut: String = kept.chars().take(200).collect();
    let cut = cut.trim_end();
    if cut.is_empty() {
        "file".into()
    } else {
        cut.into()
    }
}

/// Words sent with a file: unsafe characters other than newline dropped, at most 2000 characters.
fn clean_text(raw: &str) -> Option<String> {
    let t: String = raw
        .chars()
        .filter(|c| *c == '\n' || !unsafe_char(*c))
        .take(2000)
        .collect();
    (!t.trim().is_empty()).then_some(t)
}

/// A fetched Inbox file stays this long, so a download that broke off can be repeated; then the purge takes it.
pub const FETCHED_KEEP_SECS: i64 = 86_400;

/// Inbox file bytes that wait for a workspace: files of webhook messages to it that it has not both acked and
/// fetched. The ack alone is not enough: a workspace acks a message when it is saved, before it fetches the file.
fn inbox_used(c: &rusqlite::Connection, ws: &str) -> rusqlite::Result<u64> {
    c.query_row(
        "SELECT COALESCE(SUM(b.size),0) FROM webhook_blobs wb JOIN messages m ON m.id=wb.msg_id
         JOIN blobs b ON b.id=wb.blob_id WHERE m.type='webhook' AND m.to_addr=?1
           AND (m.acked_at IS NULL OR wb.fetched_at IS NULL)",
        [ws],
        |r| r.get::<_, i64>(0),
    )
    .map(|n| n.max(0) as u64)
}

/// Make room on the disk: fetched files of this workspace go before their day is over, the oldest first, until
/// `size` more bytes fit into `max`. So all its Inbox files together, fetched or not, never pass the limit.
/// Returns the files to delete once the caller has committed.
fn drop_fetched(
    c: &rusqlite::Connection,
    ws: &str,
    size: u64,
    max: u64,
) -> rusqlite::Result<Vec<String>> {
    let held: Vec<(String, u64, bool)> = c
        .prepare(
            "SELECT b.id, b.size, m.acked_at IS NOT NULL AND wb.fetched_at IS NOT NULL
             FROM webhook_blobs wb JOIN messages m ON m.id=wb.msg_id JOIN blobs b ON b.id=wb.blob_id
             WHERE m.type='webhook' AND m.to_addr=?1 ORDER BY m.seq",
        )?
        .query_map([ws], |r| {
            Ok((r.get(0)?, r.get::<_, i64>(1)?.max(0) as u64, r.get(2)?))
        })?
        .collect::<rusqlite::Result<_>>()?;
    let mut total = held.iter().map(|x| x.1).sum::<u64>().saturating_add(size);
    let mut gone = Vec::new();
    for (blob, bytes, fetched) in held {
        if total <= max {
            break;
        }
        if fetched {
            c.execute("DELETE FROM webhook_blobs WHERE blob_id=?1", [&blob])?;
            c.execute("DELETE FROM blobs WHERE id=?1", [&blob])?;
            total -= bytes;
            gone.push(blob);
        }
    }
    Ok(gone)
}

/// The workspace has fetched this file. Only the first time counts; nothing happens for any other file.
pub fn mark_fetched(c: &rusqlite::Connection, blob: &str, at: i64) -> rusqlite::Result<usize> {
    c.execute(
        "UPDATE webhook_blobs SET fetched_at=?2 WHERE blob_id=?1 AND fetched_at IS NULL",
        params![blob, at],
    )
}

/// POST/PUT /inbox/<id>?token=whk_...&name=...&text=... : the body is ONE file for the workspace's Inbox.
pub async fn inbox_call(
    State(app): State<AppState>,
    Path(id): Path<String>,
    Query(mut q): Query<HashMap<String, String>>,
    headers: HeaderMap,
    body: axum::body::Body,
) -> Response {
    let token = q.remove("token").unwrap_or_default();
    match inbox_deliver(app, id, token, q, headers, body).await {
        Ok(Ok(v)) => (StatusCode::ACCEPTED, Json(v)).into_response(),
        Ok(Err(limit)) => limited(limit),
        Err(e) => e.into_response(),
    }
}

async fn inbox_deliver(
    app: AppState,
    id: String,
    token: String,
    q: HashMap<String, String>,
    headers: HeaderMap,
    body: axum::body::Body,
) -> Res<Result<Value, WebhookLimit>> {
    // (a) to (c): nothing is read or stored before these
    let (ws, mode, ticket) = {
        let c = app.db.lock().unwrap();
        let row: Option<(String, String, Option<String>, String, bool)> = c
            .query_row(
                "SELECT workspace,mode,ticket,token_hash,used=1 FROM webhooks WHERE id=?1 AND inbox=1",
                [&id],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
            )
            .optional()?;
        let Some((ws, mode, ticket, hash, used)) = row else {
            return Err(not_found("No such webhook."));
        };
        if !ct_eq(&hash, &token_hash(&token)) {
            return Err(unauthorized());
        }
        if crate::idle::unlinked(&c, &ws) {
            return Err(unlinked_address());
        }
        if mode != "permanent" && used {
            return Err(gone("This webhook was already used."));
        }
        (ws, mode, ticket)
    };
    let too_big = "A file can be at most 25 MB.";
    // (d) the size must be announced (411), and not above the cap (413)
    let announced = headers
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u64>().ok())
        .ok_or_else(length_required)?;
    if announced > MAX_INBOX_FILE as u64 {
        return Err(too_large(too_big));
    }
    // the day's calls and bytes and the workspace's room are checked before the body is read, counted after it
    if let Err(limit) = app.webhook_peek_inbox(&id, announced, now()) {
        return Ok(Err(limit));
    }
    {
        let c = app.db.lock().unwrap();
        if inbox_used(&c, &ws)?.saturating_add(announced) > app.inbox_store_max.load(Relaxed) {
            return Err(inbox_full());
        }
    }
    // (e) and (f): an own bucket (never the workspace's own upload share), then the global upload slots
    let _share = take_inbox_slot(&app, &id, &ws)?;
    let (mut buf, sha) = crate::api::read_capped(
        &app,
        &crate::api::INBOX_UPLOADS,
        body,
        MAX_INBOX_FILE,
        too_big,
    )
    .await?;
    if buf.is_empty() {
        return Err(invalid("Send the file as the body."));
    }
    let size = buf.len();
    // (g) counted after the body is read and before anything is stored
    if let Err(limit) = app.webhook_admit_inbox(&id, size as u64, now()) {
        return Ok(Err(limit));
    }
    let name = clean_file_name(q.get("name").map(String::as_str).unwrap_or(""));
    let content_type: String = headers
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .chars()
        .filter(|c| !unsafe_char(*c))
        .take(100)
        .collect();
    let blob_id = rand_id("b_", 16);
    let mut wh_body = json!({"webhook_id": id, "inbox": true, "verified": false,
        "file": {"blob_id": blob_id, "name": name, "size": size, "sha256": sha, "content_type": content_type}});
    if let Some(t) = q.get("text").and_then(|t| clean_text(t)) {
        wh_body["text"] = t.into();
    }
    crate::crypto::seal_in_place(&app.key, &blob_id, &mut buf);
    crate::api::store_blob(&app.blob_path(&blob_id), &buf)
        .await
        .map_err(internal)?;
    drop(buf);
    let stored: Res<Vec<String>> = (|| {
        let mut c = app.db.lock().unwrap();
        let tx = c.transaction()?;
        let n = tx.execute(
            "UPDATE webhooks SET last_call_at=?2, used=1 WHERE id=?1 AND (mode='permanent' OR used=0)",
            params![id, now()],
        )?;
        if n == 0 {
            return Err(gone("This webhook was already used."));
        }
        // again before storing, under the database lock: two calls at once cannot both fit into the last room
        if inbox_used(&tx, &ws)?.saturating_add(size as u64) > app.inbox_store_max.load(Relaxed) {
            return Err(inbox_full());
        }
        let gone = drop_fetched(&tx, &ws, size as u64, app.inbox_store_max.load(Relaxed))?;
        tx.execute(
            "INSERT INTO blobs(id,uploader,size,sha256,created_at) VALUES(?1,?2,?3,?4,?5)",
            params![blob_id, format!("webhook:{id}"), size as i64, sha, now()],
        )?;
        let m = store::system_message(
            &tx,
            &app.key,
            &format!("webhook:{id}"),
            &ws,
            "webhook",
            ticket.as_deref(),
            None,
            wh_body,
        )?;
        tx.execute(
            "INSERT INTO webhook_blobs(blob_id,msg_id) VALUES(?1,?2)",
            params![blob_id, m["id"].as_str().unwrap_or("")],
        )?;
        tx.commit()?;
        Ok(gone)
    })();
    let _ = mode;
    let gone = match stored {
        Ok(gone) => gone,
        Err(e) => {
            // no row, no file
            let _ = tokio::fs::remove_file(app.blob_path(&blob_id)).await;
            return Err(e);
        }
    };
    for old in &gone {
        let _ = tokio::fs::remove_file(app.blob_path(old)).await;
    }
    app.notify.notify_waiters();
    Ok(Ok(json!({"ok": true, "size": size, "sha256": sha})))
}

/// An Inbox upload in flight; given back when the request ends, however it ends.
struct InboxSlot {
    app: AppState,
    keys: [String; 2],
}

impl Drop for InboxSlot {
    fn drop(&mut self) {
        let mut live = self
            .app
            .inbox_uploads
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        for k in &self.keys {
            if let Some(n) = live.get_mut(k) {
                *n -= 1;
                if *n == 0 {
                    live.remove(k);
                }
            }
        }
    }
}

/// At most 1 Inbox upload at a time per address and 2 per workspace for all its Inbox addresses together.
fn take_inbox_slot(app: &AppState, id: &str, ws: &str) -> Res<InboxSlot> {
    let keys = [format!("wh:{id}"), format!("ws:{ws}")];
    let mut live = app.inbox_uploads.lock().unwrap_or_else(|e| e.into_inner());
    let busy = |k: &str, max: usize| live.get(k).copied().unwrap_or(0) >= max;
    if busy(&keys[0], 1) || busy(&keys[1], 2) {
        return Err(ApiError {
            status: StatusCode::TOO_MANY_REQUESTS,
            code: "rate_limited",
            message: "Too many files at once. Try again when one has finished.".into(),
        });
    }
    for k in &keys {
        *live.entry(k.clone()).or_insert(0) += 1;
    }
    Ok(InboxSlot {
        app: app.clone(),
        keys,
    })
}
