//! Webhooks: created by workspaces, called by the outside world, delivered as `webhook` messages.
use crate::error::*;
use crate::state::{AppState, WebhookLimit};
use crate::store;
use crate::util::*;
use crate::{api::parse_body, auth};
use axum::body::Bytes;
use axum::extract::{Path, Query, State};
use axum::http::{header, HeaderMap, Method, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use rusqlite::{params, OptionalExtension};
use serde_json::{json, Map, Value};
use std::collections::HashMap;

const MAX_PAYLOAD: usize = 1024 * 1024;
/// Stripe-style calls older or newer than this many seconds are refused (replay window, message-standard.md §5.8).
pub const REPLAY_WINDOW: i64 = 300;

/// Columns and the replay table for verified webhooks (message-standard.md §5.8). Older databases get them too.
pub fn init(c: &rusqlite::Connection) -> rusqlite::Result<()> {
    let _ = c.execute("ALTER TABLE webhooks ADD COLUMN verify TEXT", []);
    let _ = c.execute("ALTER TABLE webhooks ADD COLUMN secret BLOB", []);
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS webhook_seen(webhook TEXT NOT NULL, mark TEXT NOT NULL, at INTEGER NOT NULL,
            PRIMARY KEY(webhook, mark));",
    )
}

/// HMAC-SHA256 (RFC 2104) with sha2.
pub fn hmac_sha256(key: &[u8], msg: &[u8]) -> [u8; 32] {
    use sha2::{Digest, Sha256};
    let mut k = [0u8; 64];
    if key.len() > 64 {
        k[..32].copy_from_slice(&Sha256::digest(key));
    } else {
        k[..key.len()].copy_from_slice(key);
    }
    let mut inner = Sha256::new();
    inner.update(k.map(|b| b ^ 0x36));
    inner.update(msg);
    let mut outer = Sha256::new();
    outer.update(k.map(|b| b ^ 0x5c));
    outer.update(inner.finalize());
    outer.finalize().into()
}

/// Check a call against the service's proof. Ok(mark) = the replay mark to remember; Err(words) = refused.
fn verify_call(
    kind: &str,
    secret: &[u8],
    headers: &HeaderMap,
    body: &[u8],
    now: i64,
) -> Result<String, &'static str> {
    let hv = |n: &str| headers.get(n).and_then(|v| v.to_str().ok()).unwrap_or("");
    match kind {
        "github" => {
            let sig = hv("x-hub-signature-256");
            let want = format!("sha256={}", hex::encode(hmac_sha256(secret, body)));
            if sig.is_empty() || !ct_eq(sig, &want) {
                return Err("The call's signature does not match this webhook's secret.");
            }
            let delivery = hv("x-github-delivery");
            if delivery.is_empty() || delivery.len() > 100 {
                return Err("The call has no delivery id.");
            }
            Ok(format!("gh:{delivery}"))
        }
        "stripe" => {
            let head = hv("stripe-signature");
            let mut ts: Option<i64> = None;
            let mut sigs: Vec<&str> = vec![];
            for part in head.split(',') {
                match part.trim().split_once('=') {
                    Some(("t", v)) => ts = v.parse().ok(),
                    Some(("v1", v)) => sigs.push(v),
                    _ => {}
                }
            }
            let Some(ts) = ts else {
                return Err("The call has no timestamp.");
            };
            if (now - ts).abs() > REPLAY_WINDOW {
                return Err("The call is too old or from the future.");
            }
            let mut signed = format!("{ts}.").into_bytes();
            signed.extend_from_slice(body);
            let want = hex::encode(hmac_sha256(secret, &signed));
            let Some(hit) = sigs.into_iter().find(|s| ct_eq(s, &want)) else {
                return Err("The call's signature does not match this webhook's secret.");
            };
            Ok(format!("st:{hit}"))
        }
        _ => Err("Unknown kind of proof."),
    }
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
    // given; stripe makes its own signing secret, which the workspace passes in
    let verify = match v.get("verify") {
        None | Some(Value::Null) => None,
        Some(x) => match x.as_str() {
            Some(k @ ("github" | "stripe")) => Some(k.to_string()),
            _ => return Err(invalid("`verify` must be github or stripe.")),
        },
    };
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
            "Pass the signing secret Stripe shows for this endpoint as `secret`.",
        ));
    }
    let made =
        (verify.as_deref() == Some("github") && given.is_none()).then(|| rand_token("whs_", 24));
    let secret = given.clone().or(made.clone());
    let c = app.db.lock().unwrap();
    let me = auth::workspace(&c, &h)?;
    let id = rand_id("wh_", 10);
    let token = rand_token("whk_", 16);
    let sealed = secret
        .as_ref()
        .map(|s| crate::crypto::seal(&app.key, &format!("webhook-secret:{id}"), s.as_bytes()));
    c.execute(
        "INSERT INTO webhooks(id,workspace,mode,ticket,token_hash,created_at,verify,secret) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
        params![id, me, mode, ticket, token_hash(&token), now(), verify, sealed],
    )?;
    let url = format!("{}/webhook/{id}?token={token}", app.cfg.public_url);
    let mut out = json!({"id": id, "url": url});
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
        "last_call_at": last.map(fmt_time), "verify": r.get::<_, Option<String>>(6)?});
    if with_ws {
        o["workspace"] = r.get::<_, String>(1)?.into();
    }
    Ok(o)
}

pub const COLS: &str = "id,workspace,mode,ticket,created_at,last_call_at,verify";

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
    let (err, secs) = match deliver(app, method, id, q, headers, body) {
        Ok(Ok(s)) => return s.into_response(),
        Err(e) => return e.into_response(),
        Ok(Err(WebhookLimit::Calls(s))) => (webhook_limited(false), s),
        Ok(Err(WebhookLimit::Bytes(s))) => (webhook_limited(true), s),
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
            "SELECT workspace,mode,ticket,token_hash,verify,secret FROM webhooks WHERE id=?1",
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
    // Counted only after the token check and before anything is stored or a `once` webhook is used up.
    if let Err(limit) = app.webhook_admit(&id, body.len() as u64, now()) {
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
        // remembered for a day (GitHub retries for hours; Stripe calls past the window are refused anyway)
        tx.execute(
            "DELETE FROM webhook_seen WHERE webhook=?1 AND at<?2",
            params![id, now() - 24 * 3600],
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
