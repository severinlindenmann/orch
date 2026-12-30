//! Network reach, the relay part (ORCH-5234; contracts/reach.md, the link in contracts/reach-link.md).
//!
//! - A reach computer stands in a customer's network and belongs to one workspace. It joins with a code that
//!   workspace asked for (30 minutes, once) and is no phone, no Mac and no workspace: its token and its sign key
//!   open the `/v1/reach/computer/…` routes and nothing else.
//! - The workspace's requests and the computer's answers wait in the store of the `mac` messages under kinds of
//!   their own, so no Mac route ever sees one. The relay reads who, which action, when, how big and how it ended.
//! - Whose computer it is gets checked on every send, delivery and answer.
use crate::api::parse_body;
use crate::error::*;
use crate::mac::{self, err, exact_keys, int_field, sig_refused, MRes, MacErr, Sealed};
use crate::msgsig::{self, SigError};
use crate::state::AppState;
use crate::util::*;
use crate::{auth, macsig, store};
use axum::body::{Body, Bytes};
use axum::extract::{Path, Query, State};
use axum::http::{HeaderMap, Method, StatusCode, Uri};
use axum::response::Response;
use axum::routing::{delete, get, post, put};
use axum::{Json, Router};
use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
use base64::Engine;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::time::Duration;

pub const CODE_SECS: i64 = 1_800;
pub const CODES_OPEN: i64 = 5;
pub const COMPUTERS_MOST: i64 = 50;
/// The log outlives the longest written ok (12 months).
pub const LOG_SECS: i64 = 400 * 86_400;
const ONLINE_SECS: i64 = 90;

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    for col in ["reach_seal TEXT", "reach_seal_ms INTEGER"] {
        store::add_column(c, "workspaces", col)?;
    }
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS reach_computers(id TEXT PRIMARY KEY, ws TEXT NOT NULL, name TEXT NOT NULL,
            sign_key TEXT NOT NULL UNIQUE, token_hash TEXT NOT NULL, seal TEXT, seal_ms INTEGER,
            created_at INTEGER NOT NULL, last_seen INTEGER);
        CREATE TABLE IF NOT EXISTS reach_codes(hash TEXT PRIMARY KEY, ws TEXT NOT NULL, computer TEXT NOT NULL,
            created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS reach_log(seq INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL,
            ws TEXT NOT NULL, computer TEXT NOT NULL, name TEXT NOT NULL, id TEXT NOT NULL UNIQUE,
            action TEXT NOT NULL, size INTEGER NOT NULL, status TEXT NOT NULL, reason TEXT, back INTEGER);
        CREATE INDEX IF NOT EXISTS reach_log_ws ON reach_log(ws, seq);",
    )?;
    for col in ["switched INTEGER", "switched_at INTEGER"] {
        store::add_column(c, "reach_computers", col)?;
    }
    Ok(())
}

/// Called before `mac::purge`, which drops the messages and files a day old.
pub fn purge(c: &Connection, at: i64) {
    let _ = c.execute(
        "DELETE FROM reach_codes WHERE created_at<?1",
        [at - CODE_SECS],
    );
    let _ = c.execute("DELETE FROM reach_log WHERE at<?1", [at - LOG_SECS]);
    let _ = c.execute(
        "DELETE FROM reach_computers WHERE ws NOT IN (SELECT id FROM workspaces)",
        [],
    );
}

fn not_reachable() -> ApiError {
    err(
        StatusCode::FORBIDDEN,
        "not_reachable",
        "This is not a reach computer of this workspace.",
    )
}

pub(crate) fn wrong_kind() -> ApiError {
    err(
        StatusCode::FORBIDDEN,
        "wrong_kind",
        "That computer does another job. A computer does one: share its power or give network reach.",
    )
}

// ---------- the computer ----------

struct Computer {
    id: String,
    ws: String,
    name: String,
    sign_key: Vec<u8>,
}

fn row(c: &Connection, id: &str) -> rusqlite::Result<Option<(Computer, String)>> {
    c.query_row(
        "SELECT r.id, r.ws, r.name, r.sign_key, r.token_hash FROM reach_computers r JOIN workspaces w ON w.id=r.ws
         WHERE r.id=?1",
        [id],
        |r| {
            let key: String = r.get(3)?;
            Ok((
                Computer {
                    id: r.get(0)?,
                    ws: r.get(1)?,
                    name: r.get(2)?,
                    sign_key: hex::decode(key).unwrap_or_default(),
                },
                r.get(4)?,
            ))
        },
    )
    .optional()
}

/// Is `id` a reach computer of `ws`?
pub(crate) fn is_mine(c: &Connection, id: &str, ws: &str) -> rusqlite::Result<bool> {
    Ok(row(c, id)?.is_some_and(|(r, _)| r.ws == ws))
}

fn token_of(c: &Connection, h: &HeaderMap) -> Res<Computer> {
    let (Some(id), Some(tok)) = (
        h.get("x-orch-computer").and_then(|v| v.to_str().ok()),
        auth::bearer(h),
    ) else {
        return Err(unauthorized());
    };
    match row(c, id)? {
        Some((r, hash)) if ct_eq(&hash, &token_hash(tok)) => Ok(r),
        _ => Err(unauthorized()),
    }
}

/// A call of a reach computer: its token, and its sign key's fresh signature over this call.
fn computer(
    app: &AppState,
    c: &Connection,
    h: &HeaderMap,
    method: &Method,
    uri: &Uri,
    body: &[u8],
) -> Res<Computer> {
    let r = token_of(c, h)?;
    mac::signed_call(app, c, h, method, uri, body, &r.sign_key)?;
    c.execute(
        "UPDATE reach_computers SET last_seen=?2 WHERE id=?1",
        params![r.id, now()],
    )?;
    Ok(r)
}

/// The bytes a computer signs to join: the code goes to this relay, for this key and name, and nowhere else.
pub fn join_text(origin: &str, code: &str, name: &str) -> Vec<u8> {
    let mut v = b"orch-reach-join".to_vec();
    for p in [origin, code, name] {
        v.push(0);
        v.extend_from_slice(p.as_bytes());
    }
    v
}

fn remove(c: &Connection, id: &str) -> rusqlite::Result<usize> {
    c.execute(
        "DELETE FROM mac_msgs WHERE kind IN ('rreq','rres','rcheck','rhint') AND (to_addr=?1 OR from_addr=?1)",
        [id],
    )?;
    c.execute("DELETE FROM reach_codes WHERE computer=?1", [id])?;
    c.execute("DELETE FROM reach_computers WHERE id=?1", [id])
}

pub fn router() -> Router<AppState> {
    let files = || axum::extract::DefaultBodyLimit::disable();
    Router::new()
        // the workspace
        .route("/v1/reach/codes", post(new_code))
        .route("/v1/reach/computers", get(computers))
        .route("/v1/reach/computers/:id", delete(ws_remove))
        .route("/v1/reach/seal-key", put(ws_seal_key))
        .route("/v1/reach/requests", post(ws_send))
        .route("/v1/reach/results", get(ws_results))
        .route("/v1/reach/results/ack", post(ws_ack))
        .route("/v1/reach/blobs", post(ws_upload).layer(files()))
        .route("/v1/reach/blobs/:id", get(ws_download))
        .route("/v1/reach/log", get(ws_log))
        // the computer
        .route("/v1/reach/computer/join", post(join))
        .route("/v1/reach/computer/place", get(place))
        .route("/v1/reach/computer/seal-key", put(computer_seal_key))
        .route("/v1/reach/computer/switch", put(computer_switch))
        .route("/v1/reach/computer/requests", get(computer_requests))
        .route("/v1/reach/computer/ack", post(computer_ack))
        .route("/v1/reach/computer/results", post(computer_send))
        .route(
            "/v1/reach/computer/blobs",
            post(computer_upload).layer(files()),
        )
        .route("/v1/reach/computer/blobs/:id", get(computer_download))
        .route("/v1/reach/computer/leave", post(leave))
}

pub fn admin_router() -> Router<AppState> {
    Router::new()
        .route("/admin/api/reach", get(admin_list))
        .route("/admin/api/reach/:id", delete(admin_remove))
}

// ---------- joining ----------

/// `POST /v1/reach/codes`: a code for one computer of this workspace, 30 minutes, once. Only its hash is kept.
async fn new_code(State(app): State<AppState>, h: HeaderMap) -> Res<(StatusCode, Json<Value>)> {
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    crate::signgate::usable_key(&c, &ws)?;
    purge(&c, now());
    let many = |sql: &str| -> rusqlite::Result<i64> { c.query_row(sql, [&ws], |r| r.get(0)) };
    if many("SELECT COUNT(*) FROM reach_codes WHERE ws=?1")? >= CODES_OPEN
        || many("SELECT COUNT(*) FROM reach_computers WHERE ws=?1")? >= COMPUTERS_MOST
    {
        return Err(err(
            StatusCode::TOO_MANY_REQUESTS,
            "too_many",
            "This workspace has too many open codes or reach computers. Use or remove one first.",
        ));
    }
    // the computer's id is fixed now: the workspace knows which customer's code it was
    let (code, id) = (rand_token("rj_", 24), rand_id("ph_", 10));
    c.execute(
        "INSERT INTO reach_codes(hash,ws,computer,created_at) VALUES(?1,?2,?3,?4)",
        params![token_hash(&code), ws, id, now()],
    )?;
    Ok((
        StatusCode::CREATED,
        Json(json!({"code": code, "computer": id, "expires": fmt_time(now() + CODE_SECS)})),
    ))
}

/// `POST /v1/reach/computer/join` (no sign-in yet) `{code, name, sign_key, proof}`.
async fn join(State(app): State<AppState>, body: Bytes) -> Res<(StatusCode, Json<Value>)> {
    let v = parse_body(&body)?;
    let code = v["code"]
        .as_str()
        .filter(|s| s.starts_with("rj_") && s.len() <= 60)
        .ok_or_else(|| invalid("`code` is missing."))?;
    let name = mac::device_name(&v["name"])
        .ok_or_else(|| invalid("`name` must be 1 to 60 plain characters."))?;
    let b64 = |k: &str| v[k].as_str().and_then(msgsig::b64url_decode_strict);
    let c = app.db.lock().unwrap();
    let hash = token_hash(code);
    let of: Option<(String, String)> = c
        .query_row(
            "SELECT ws, computer FROM reach_codes WHERE hash=?1 AND created_at>?2",
            params![hash, now() - CODE_SECS],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let Some((ws, id)) = of.filter(|(w, _)| store::ws_exists(&c, w)) else {
        return Err(gone(
            "This code was used or ran out. Ask the workspace for a new one.",
        ));
    };
    let text = join_text(app.cfg.public_url.trim_end_matches('/'), code, &name);
    let key = b64("sign_key")
        .filter(|k| k.len() == 33)
        .unwrap_or_default();
    if !b64("proof").is_some_and(|sig| macsig::verify_raw(&key, &text, &sig)) {
        return Err(err(
            StatusCode::UNPROCESSABLE_ENTITY,
            "bad_proof",
            "The computer did not show that it holds its key.",
        ));
    }
    let key_hex = hex::encode(&key);
    let taken: bool = c.query_row(
        "SELECT EXISTS(SELECT 1 FROM computers WHERE sign_key=?1)
            OR EXISTS(SELECT 1 FROM computer_blocks WHERE sign_key=?1)
            OR EXISTS(SELECT 1 FROM reach_computers WHERE sign_key=?1)",
        [&key_hex],
        |r| r.get(0),
    )?;
    if taken {
        return Err(wrong_kind());
    }
    let token = rand_token("rc_", 32);
    let tx = c.unchecked_transaction()?;
    c.execute("DELETE FROM reach_codes WHERE hash=?1", [&hash])?;
    c.execute(
        "INSERT INTO reach_computers(id,ws,name,sign_key,token_hash,created_at,last_seen) VALUES(?1,?2,?3,?4,?5,?6,?6)",
        params![id, ws, name, key_hex, token_hash(&token), now()],
    )?;
    let of = store::ws_name(&c, &ws).unwrap_or_default();
    crate::webapp::history(
        &c,
        "reach",
        &of,
        &format!("Reach computer {name} was added to {of}"),
    );
    tx.commit()?;
    let out = json!({"computer": id, "token": token, "workspace": place_json(&c, &ws)});
    drop(c);
    app.notify.notify_waiters();
    Ok((StatusCode::CREATED, Json(out)))
}

fn statement(c: &Connection, sql: &str, id: &str) -> Value {
    c.query_row(sql, [id], |r| r.get::<_, Option<String>>(0))
        .ok()
        .flatten()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or(Value::Null)
}

fn place_json(c: &Connection, ws: &str) -> Value {
    json!({"id": ws, "name": store::ws_name(c, ws), "sign_key": crate::signkeys::info(c, ws),
        "seal": statement(c, "SELECT reach_seal FROM workspaces WHERE id=?1", ws)})
}

/// `GET /v1/reach/computer/place`: the one workspace, its sign key and its seal key's statement. The computer
/// checks both; the relay's word is never enough.
async fn place(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let r = computer(&app, &c, &h, &method, &uri, b"")?;
    Ok(Json(place_json(&c, &r.ws)))
}

/// `POST /v1/reach/computer/leave`: the computer's person removes it.
async fn leave(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    body: Bytes,
) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let r = computer(&app, &c, &h, &method, &uri, &body)?;
    remove(&c, &r.id)?;
    crate::webapp::history(
        &c,
        "reach",
        &r.name,
        &format!("Reach computer {} left", r.name),
    );
    drop(c);
    app.notify.notify_waiters();
    Ok(Json(json!({"removed": r.id})))
}

fn list_json(c: &Connection, ws: Option<&str>) -> rusqlite::Result<Vec<Value>> {
    c.prepare(
        "SELECT r.id, r.name, r.sign_key, r.seal, r.created_at, r.last_seen, r.ws, w.name, r.switched, r.switched_at
         FROM reach_computers r JOIN workspaces w ON w.id=r.ws WHERE ?1 IS NULL OR r.ws=?1 ORDER BY r.created_at",
    )?
    .query_map([ws], |r| {
        let key = hex::decode(r.get::<_, String>(2)?).unwrap_or_default();
        let seal: Option<String> = r.get(3)?;
        let seen: Option<i64> = r.get(5)?;
        let on: Option<bool> = r.get(8)?;
        let since: Option<i64> = r.get(9)?;
        Ok(json!({"id": r.get::<_, String>(0)?, "name": r.get::<_, String>(1)?, "sign_key": B64URL.encode(&key),
            "seal": seal.and_then(|s| serde_json::from_str::<Value>(&s).ok()),
            "added_at": fmt_time(r.get(4)?), "last_seen": seen.map(fmt_time),
            "online": seen.is_some_and(|s| now() - s < ONLINE_SECS),
            "switch": on.map(|on| json!({"on": on, "since": since.map(fmt_time)})),
            "workspace": {"id": r.get::<_, String>(6)?, "name": r.get::<_, String>(7)?}}))
    })?
    .collect()
}

async fn computers(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    Ok(Json(json!({"items": list_json(&c, Some(&ws))?})))
}

async fn ws_remove(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    let Some((r, _)) = row(&c, &id)?.filter(|(r, _)| r.ws == ws) else {
        // not joined yet: its code opens nothing any more
        c.execute(
            "DELETE FROM reach_codes WHERE computer=?1 AND ws=?2",
            [&id, &ws],
        )?;
        return Err(not_found("No such reach computer."));
    };
    remove(&c, &id)?;
    let of = store::ws_name(&c, &ws).unwrap_or_default();
    crate::webapp::history(
        &c,
        "reach",
        &of,
        &format!("Reach computer {} was removed from {of}", r.name),
    );
    drop(c);
    app.notify.notify_waiters();
    Ok(Json(json!({"removed": id})))
}

// ---------- seal keys ----------

type Kept = Option<(Option<String>, Option<i64>)>;

fn kept(c: &Connection, sql: &str, id: &str) -> rusqlite::Result<Option<(String, i64)>> {
    let k: Kept = c
        .query_row(sql, [id], |r| Ok((r.get(0)?, r.get(1)?)))
        .optional()?;
    Ok(k.and_then(|(s, m)| Some((s?, m?))))
}

/// `PUT /v1/reach/seal-key` `{envelope}`: this workspace's seal key for its reach computers (mac.md §1).
async fn ws_seal_key(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<StatusCode> {
    let v = parse_body(&body)?;
    let env = &v["envelope"];
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    let key = crate::signgate::usable_key(&c, &ws)?;
    if !mac::ws_statement_ok(env, &key, &ws) {
        return Err(sig_refused(SigError::BadSignature));
    }
    let e = msgsig::read_envelope(env).map_err(sig_refused)?;
    let (_, ms) = mac::read_statement(&e.signed, ("ws", &ws))?;
    let old = kept(
        &c,
        "SELECT reach_seal, reach_seal_ms FROM workspaces WHERE id=?1",
        &ws,
    )?;
    if !mac::keep_statement(old, env, ms)? {
        return Ok(StatusCode::OK);
    }
    c.execute(
        "UPDATE workspaces SET reach_seal=?2, reach_seal_ms=?3 WHERE id=?1",
        params![ws, env.to_string(), ms],
    )?;
    Ok(StatusCode::CREATED)
}

async fn computer_seal_key(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    body: Bytes,
) -> Res<StatusCode> {
    let c = app.db.lock().unwrap();
    let r = computer(&app, &c, &h, &method, &uri, &body)?;
    let v = parse_body(&body)?;
    let env = &v["envelope"];
    let signed = macsig::verify(env, "seal-key", &r.sign_key).map_err(sig_refused)?;
    let (_, ms) = mac::read_statement(&signed, ("device", &r.id))?;
    let old = kept(
        &c,
        "SELECT seal, seal_ms FROM reach_computers WHERE id=?1",
        &r.id,
    )?;
    if !mac::keep_statement(old, env, ms)? {
        return Ok(StatusCode::OK);
    }
    c.execute(
        "UPDATE reach_computers SET seal=?2, seal_ms=?3 WHERE id=?1",
        params![r.id, env.to_string(), ms],
    )?;
    Ok(StatusCode::CREATED)
}

/// `PUT /v1/reach/computer/switch` `{on}`: what the person there chose, for the workspace to show. It allows nothing.
async fn computer_switch(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    body: Bytes,
) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let r = computer(&app, &c, &h, &method, &uri, &body)?;
    let on = parse_body(&body)?["on"]
        .as_bool()
        .ok_or_else(|| bad("on"))?;
    c.execute(
        "UPDATE reach_computers SET switched=?2, switched_at=?3 WHERE id=?1 AND switched IS NOT ?2",
        params![r.id, on, now()],
    )?;
    Ok(Json(json!({"on": on})))
}

// ---------- messages ----------

fn bad(f: &'static str) -> ApiError {
    sig_refused(SigError::BadField(f))
}

fn text<'a>(m: &'a Map<String, Value>, k: &'static str) -> Res<&'a str> {
    m.get(k).and_then(Value::as_str).ok_or_else(|| bad(k))
}

fn id_of<'a>(m: &'a Map<String, Value>, k: &'static str, prefix: &str) -> Res<&'a str> {
    let s = text(m, k)?;
    if mac::valid_mid(s, prefix) {
        Ok(s)
    } else {
        Err(bad(k))
    }
}

/// One step of the key check (reach-link.md §3), in either direction.
fn check_step(m: &Map<String, Value>, steps: &[&str], extra: &[&str]) -> Res<()> {
    let mut want = vec![
        "v",
        "id",
        "from",
        "to",
        "type",
        "round",
        "step",
        "value",
        "created_ms",
    ];
    want.extend_from_slice(extra);
    exact_keys(m, &want, &[])?;
    id_of(m, "id", "rk_")?;
    id_of(m, "round", "kr_")?;
    if !steps.contains(&text(m, "step")?) {
        return Err(bad("step"));
    }
    if !msgsig::b64url_decode_strict(text(m, "value")?).is_some_and(|b| b.len() == 32) {
        return Err(bad("value"));
    }
    Ok(())
}

/// The same id again: `Some(true)` the same bytes, `Some(false)` others.
fn seen(c: &Connection, id: &str, digest: &str) -> rusqlite::Result<Option<bool>> {
    let old: Option<Option<String>> = c
        .query_row("SELECT digest FROM mac_msgs WHERE id=?1", [id], |r| {
            r.get(0)
        })
        .optional()?;
    Ok(old.map(|d| d.as_deref() == Some(digest)))
}

fn size_of(s: &Option<Sealed>) -> i64 {
    match s {
        Some(Sealed::Inline(n)) => *n as i64,
        Some(Sealed::Blob(_, n, _)) => *n,
        None => 0,
    }
}

/// `POST /v1/reach/requests` `{envelope}`: a `reach` request, or this workspace's step of the key check.
async fn ws_send(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> MRes<(StatusCode, Json<Value>)> {
    let v = parse_body(&body)?;
    let env = &v["envelope"];
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    sweep(&c)?;
    let key = crate::signgate::usable_key(&c, &ws)?;
    let e = msgsig::read_envelope(env).map_err(sig_refused)?;
    if msgsig::key_id(&key) != e.key_id {
        return Err(sig_refused(SigError::UnknownKey).into());
    }
    if !msgsig::verify_raw(&key, &msgsig::signature_input("msg", &e.signed), &e.sig) {
        return Err(sig_refused(SigError::BadSignature).into());
    }
    let m = msgsig::read_strict_json(&e.signed)
        .map_err(|_| sig_refused(SigError::BadJson("request")))?;
    if m.get("v").and_then(Value::as_i64) != Some(1) {
        return Err(bad("v").into());
    }
    let (action, sealed) = match text(&m, "type")? {
        "reach" => {
            exact_keys(
                &m,
                &[
                    "v",
                    "id",
                    "from",
                    "to",
                    "type",
                    "action",
                    "created_ms",
                    "expires_ms",
                    "sealed",
                ],
                &[],
            )?;
            id_of(&m, "id", "rq_")?;
            let a = text(&m, "action")?;
            if !matches!(a, "reach.run" | "reach.end") {
                return Err(bad("action").into());
            }
            (a, Some(mac::read_sealed(&m["sealed"])?))
        }
        "reach_check" => {
            check_step(&m, &["nonce"], &["expires_ms"])?;
            ("reach.check", None)
        }
        _ => return Err(bad("type").into()),
    };
    let (id, to) = (text(&m, "id")?, text(&m, "to")?);
    if text(&m, "from")? != ws {
        return Err(sig_refused(SigError::WrongSender).into());
    }
    let (created, expires) = (int_field(&m, "created_ms")?, int_field(&m, "expires_ms")?);
    if expires <= created || expires > created + mac::REQ_LIFE_MS {
        return Err(bad("expires_ms").into());
    }
    let digest = sha256_hex(&e.signed);
    match seen(&c, id, &digest)? {
        Some(true) => {
            return Ok((
                StatusCode::OK,
                Json(json!({"id": id, "status": "duplicate"})),
            ))
        }
        Some(false) => return Err(sig_refused(SigError::Replayed).into()),
        None => {}
    }
    // the log keeps an id longer than the message: used again, it would run without a line of its own
    if c.query_row(
        "SELECT EXISTS(SELECT 1 FROM reach_log WHERE id=?1)",
        [id],
        |r| r.get(0),
    )? {
        return Err(sig_refused(SigError::Replayed).into());
    }
    let now_ms = now() * 1000;
    let skew = mac::SIG_SKEW * 1000;
    if created > now_ms + skew || expires > now_ms + mac::REQ_LIFE_MS + skew {
        return Err(bad("created_ms").into());
    }
    if expires <= now_ms {
        return Err(err(
            StatusCode::UNPROCESSABLE_ENTITY,
            "expired",
            "This request ran out before it reached the relay.",
        )
        .into());
    }
    let Some((r, _)) = row(&c, to)?.filter(|(r, _)| r.ws == ws) else {
        let a_mac: bool = c.query_row(
            "SELECT EXISTS(SELECT 1 FROM computers WHERE id=?1)",
            [to],
            |r| r.get(0),
        )?;
        return Err(if a_mac { wrong_kind() } else { not_reachable() }.into());
    };
    let tx = c.unchecked_transaction()?;
    if action == "reach.run" {
        mac::count_request(&c, &ws, to)?;
    } else {
        mac::count_free(&c, &ws, to)?; // an end is never held back by the day's number of commands
    }
    let blob = match &sealed {
        Some(s) => mac::claim_blob(&c, s, &ws, id)?,
        None => None,
    };
    c.execute(
        "INSERT INTO mac_msgs(id,kind,from_addr,to_addr,action,envelope,digest,blob_id,size,created_at,expires_ms)
         VALUES(?1,'rreq',?2,?3,?4,?5,?6,?7,?8,?9,?10)",
        params![
            id,
            ws,
            to,
            action,
            env.to_string(),
            digest,
            blob,
            size_of(&sealed),
            now(),
            expires
        ],
    )?;
    if action != "reach.check" {
        c.execute(
            "INSERT INTO reach_log(at,ws,computer,name,id,action,size,status) VALUES(?1,?2,?3,?4,?5,?6,?7,'sent')",
            params![now(), ws, to, r.name, id, action, size_of(&sealed)],
        )?;
    }
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok((
        StatusCode::CREATED,
        Json(json!({"id": id, "status": "queued"})),
    ))
}

/// A request nobody took in its 2 minutes: the workspace gets a hint (unsigned, reach.md §6).
fn sweep(c: &Connection) -> rusqlite::Result<()> {
    let due: Vec<(String, String, String, String)> = c
        .prepare(
            "SELECT id, to_addr, from_addr, action FROM mac_msgs WHERE kind='rreq' AND status IS NULL
             AND taken_at IS NULL AND answered=0 AND expires_ms<=?1",
        )?
        .query_map([now() * 1000], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
        })?
        .collect::<Result<_, _>>()?;
    for (rid, from, ws, action) in &due {
        c.execute(
            "UPDATE mac_msgs SET status='not_delivered' WHERE id=?1",
            [rid],
        )?;
        if action != "reach.check" {
            c.execute(
                "INSERT INTO mac_msgs(id,kind,from_addr,to_addr,reply_to,status,created_at)
                 VALUES(?1,'rhint',?2,?3,?4,'not_delivered',?5)",
                params![rand_id("mr_", 20), from, ws, rid, now()],
            )?;
            c.execute(
                "UPDATE reach_log SET status='not_delivered' WHERE id=?1 AND status='sent'",
                [rid],
            )?;
        }
    }
    Ok(())
}

fn items(c: &Connection, sql: &str, p: &[&dyn rusqlite::ToSql]) -> rusqlite::Result<Vec<Value>> {
    c.prepare(&format!(
        "SELECT id, kind, reply_to, status, envelope FROM mac_msgs WHERE {sql} ORDER BY seq LIMIT 50"
    ))?
    .query_map(p, |r| {
        let (id, kind): (String, String) = (r.get(0)?, r.get(1)?);
        let env: Option<String> = r.get(4)?;
        if kind == "rhint" {
            return Ok(json!({"id": id, "relay": true, "reply_to": r.get::<_, Option<String>>(2)?,
                "status": r.get::<_, Option<String>>(3)?}));
        }
        Ok(json!({"id": id, "envelope": env.and_then(|s| serde_json::from_str::<Value>(&s).ok())}))
    })?
    .collect()
}

fn wait_of(q: &HashMap<String, String>) -> Res<tokio::time::Instant> {
    let s = match q.get("wait") {
        None => 0,
        Some(w) => w
            .parse::<u64>()
            .ok()
            .filter(|n| *n <= 30)
            .ok_or_else(|| invalid("`wait` must be 0 to 30 seconds."))?,
    };
    Ok(tokio::time::Instant::now() + Duration::from_secs(s))
}

/// Ask `look` again on every news until it has something or `until` is over.
async fn poll(
    app: &AppState,
    until: tokio::time::Instant,
    look: impl Fn(&Connection) -> Res<Vec<Value>>,
) -> Res<Json<Value>> {
    loop {
        let news = app.notify.notified();
        tokio::pin!(news);
        news.as_mut().enable();
        let got = {
            let c = app.db.lock().unwrap();
            sweep(&c)?;
            look(&c)?
        };
        if !got.is_empty() || tokio::time::Instant::now() >= until {
            return Ok(Json(json!({ "items": got })));
        }
        tokio::select! {
            _ = &mut news => {}
            _ = tokio::time::sleep_until(until) => {}
            _ = app.stopping() => return Ok(Json(json!({"items": []}))),
            _ = tokio::time::sleep(Duration::from_secs(5)) => {}
        }
    }
}

/// `GET /v1/reach/results?wait=0..30`: answers, key check steps and hints for this workspace, until acked.
async fn ws_results(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    let until = wait_of(&q)?;
    let ws = auth::workspace(&app.db.lock().unwrap(), &h)?;
    poll(&app, until, |c| {
        Ok(items(
            c,
            "to_addr=?1 AND kind IN ('rres','rcheck','rhint')",
            &[&ws],
        )?)
    })
    .await
}

async fn ws_ack(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let Some(ids) = v["ids"]
        .as_array()
        .filter(|a| !a.is_empty() && a.len() <= 100)
    else {
        return Err(invalid("`ids` must be a list of 1 to 100 message ids."));
    };
    let (n, old) = {
        let c = app.db.lock().unwrap();
        let ws = auth::workspace(&c, &h)?;
        let mut n = 0;
        for id in ids.iter().filter_map(Value::as_str) {
            n += c.execute(
                "DELETE FROM mac_msgs WHERE id=?1 AND to_addr=?2 AND kind IN ('rres','rcheck','rhint')",
                params![id, ws],
            )?;
        }
        (n, mac::purge(&c, now()))
    };
    mac::delete_files(&app, old).await;
    Ok(Json(json!({ "acked": n })))
}

/// `GET /v1/reach/computer/requests?wait=0..30`: what waits for this computer, from its own workspace only.
async fn computer_requests(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    let until = wait_of(&q)?;
    let me = computer(&app, &app.db.lock().unwrap(), &h, &method, &uri, b"")?;
    poll(&app, until, |c| {
        // removed while it waited: it learns that now, and gets nothing more
        if !is_mine(c, &me.id, &me.ws)? {
            return Err(unauthorized());
        }
        Ok(items(
            c,
            "to_addr=?1 AND from_addr=?2 AND kind='rreq' AND status IS NULL AND taken_at IS NULL AND answered=0
             AND expires_ms>?3",
            &[&me.id, &me.ws, &(now() * 1000)],
        )?)
    })
    .await
}

/// `POST /v1/reach/computer/ack` `{id}`: the computer has it. Its file goes; it is not handed out again.
async fn computer_ack(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    body: Bytes,
) -> Res<Json<Value>> {
    let (id, old) = {
        let c = app.db.lock().unwrap();
        let me = computer(&app, &c, &h, &method, &uri, &body)?;
        let v = parse_body(&body)?;
        let id = v["id"].as_str().unwrap_or_default().to_string();
        sweep(&c)?;
        let known: Option<(Option<i64>, Option<String>, String)> = c
            .query_row(
                "SELECT taken_at, status, action FROM mac_msgs WHERE id=?1 AND kind='rreq' AND to_addr=?2 AND from_addr=?3",
                params![id, me.id, me.ws],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .optional()?;
        let Some((taken, status, action)) = known else {
            return Err(not_found("No such request for this computer."));
        };
        if status.is_some() {
            return Err(gone("This request ran out before the computer took it."));
        }
        if taken.is_none() {
            c.execute(
                "UPDATE mac_msgs SET taken_at=?2 WHERE id=?1",
                params![id, now()],
            )?;
            if action != "reach.check" {
                c.execute(
                    "UPDATE reach_log SET status='taken' WHERE id=?1 AND status='sent'",
                    [&id],
                )?;
            }
        }
        (id.clone(), drop_file(&c, &id)?)
    };
    mac::delete_files(&app, old).await;
    Ok(Json(json!({"id": id, "status": "taken"})))
}

/// The file of a request goes when the request was taken or answered.
fn drop_file(c: &Connection, rid: &str) -> rusqlite::Result<Vec<String>> {
    c.prepare("DELETE FROM mac_blobs WHERE named_by=?1 RETURNING id")?
        .query_map([rid], |r| r.get(0))?
        .collect()
}

/// `POST /v1/reach/computer/results` `{envelope}`: a `reach_result`, or the computer's step of the key check.
async fn computer_send(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let (code, out, old) = store_answer(&app, &method, &uri, &h, &body)?;
    mac::delete_files(&app, old).await;
    app.notify.notify_waiters();
    Ok((code, out))
}

const REASONS: [&str; 12] = [
    "bad_request",
    "wrong_kind",
    "off",
    "ended",
    "not_listed",
    "no_login",
    "busy",
    "timeout",
    "no_sandbox",
    "too_big",
    "interrupted",
    "upload_failed",
];

fn store_answer(
    app: &AppState,
    method: &Method,
    uri: &Uri,
    h: &HeaderMap,
    body: &Bytes,
) -> Res<(StatusCode, Json<Value>, Vec<String>)> {
    let c = app.db.lock().unwrap();
    let me = computer(app, &c, h, method, uri, body)?;
    let v = parse_body(body)?;
    let env = &v["envelope"];
    let signed = macsig::verify(env, "msg", &me.sign_key).map_err(sig_refused)?;
    let m =
        msgsig::read_strict_json(&signed).map_err(|_| sig_refused(SigError::BadJson("result")))?;
    if m.get("v").and_then(Value::as_i64) != Some(1) {
        return Err(bad("v"));
    }
    let result = match text(&m, "type")? {
        "reach_result" => true,
        "reach_check" => false,
        _ => return Err(bad("type")),
    };
    let sealed = if result {
        exact_keys(
            &m,
            &[
                "v",
                "id",
                "from",
                "to",
                "type",
                "reply_to",
                "status",
                "created_ms",
            ],
            &["reason", "sealed"],
        )?;
        id_of(&m, "id", "ra_")?;
        id_of(&m, "reply_to", "rq_")?;
        let status = text(&m, "status")?;
        // reach.md §6: `done` alone has no reason; only `done` and `failed` carry something sealed
        let reason_ok = match m.get("reason") {
            None => status == "done",
            Some(r) => status != "done" && r.as_str().is_some_and(|r| REASONS.contains(&r)),
        };
        if !matches!(status, "done" | "refused" | "failed" | "cancelled") {
            return Err(bad("status"));
        }
        if !reason_ok {
            return Err(bad("reason"));
        }
        match m.get("sealed") {
            None => None,
            Some(s) if matches!(status, "done" | "failed") => Some(mac::read_sealed(s)?),
            Some(_) => return Err(bad("sealed")),
        }
    } else {
        check_step(&m, &["commit", "reveal"], &[])?;
        None
    };
    int_field(&m, "created_ms")?;
    if text(&m, "from")? != me.id {
        return Err(sig_refused(SigError::WrongSender));
    }
    if text(&m, "to")? != me.ws {
        return Err(not_reachable());
    }
    let id = text(&m, "id")?;
    let digest = sha256_hex(&signed);
    match seen(&c, id, &digest)? {
        Some(true) => {
            return Ok((
                StatusCode::OK,
                Json(json!({"id": id, "status": "duplicate"})),
                vec![],
            ))
        }
        Some(false) => return Err(sig_refused(SigError::Replayed)),
        None => {}
    }
    let tx = c.unchecked_transaction()?;
    if !result {
        mac::step_room(&c, "rcheck", &me.id, &me.ws, &signed)?;
    }
    let mut old = vec![];
    let reply = m.get("reply_to").and_then(Value::as_str);
    let status = m.get("status").and_then(Value::as_str);
    if let Some(rid) = reply {
        let n = c.execute(
            "UPDATE mac_msgs SET answered=1, taken_at=COALESCE(taken_at, ?4) WHERE id=?1 AND kind='rreq'
             AND to_addr=?2 AND from_addr=?3 AND answered=0",
            params![rid, me.id, me.ws, now()],
        )?;
        if n != 1 {
            return Err(err(
                StatusCode::CONFLICT,
                "no_request",
                "There is no open request from this workspace to this computer with that id.",
            ));
        }
        old = drop_file(&c, rid)?;
        c.execute(
            "UPDATE reach_log SET status=?2, reason=?3, back=?4 WHERE id=?1",
            params![
                rid,
                status,
                m.get("reason").and_then(Value::as_str),
                size_of(&sealed)
            ],
        )?;
    }
    let blob = match &sealed {
        Some(s) => mac::claim_blob(&c, s, &me.id, id)?,
        None => None,
    };
    c.execute(
        "INSERT INTO mac_msgs(id,kind,from_addr,to_addr,reply_to,status,envelope,digest,blob_id,size,created_at)
         VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11)",
        params![
            id,
            if result { "rres" } else { "rcheck" },
            me.id,
            me.ws,
            reply,
            status,
            env.to_string(),
            digest,
            blob,
            size_of(&sealed),
            now()
        ],
    )?;
    tx.commit()?;
    Ok((
        StatusCode::CREATED,
        Json(json!({"id": id, "status": "stored"})),
        old,
    ))
}

// ---------- sealed files ----------

async fn ws_upload(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Body,
) -> MRes<(StatusCode, Json<Value>)> {
    let ws = {
        let c = app.db.lock().unwrap();
        let ws = auth::workspace(&c, &h)?;
        let any: bool = c.query_row(
            "SELECT EXISTS(SELECT 1 FROM reach_computers WHERE ws=?1)",
            [&ws],
            |r| r.get(0),
        )?;
        if !any {
            return Err(not_reachable().into());
        }
        ws
    };
    Ok((
        StatusCode::CREATED,
        mac::upload(&app, &ws, true, &h, body).await?,
    ))
}

async fn ws_download(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Response> {
    let ws = auth::workspace(&app.db.lock().unwrap(), &h)?;
    mac::download(&app, &ws, &id).await
}

/// The token first, then the bytes, then the signature over exactly these bytes.
async fn computer_upload(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    body: Body,
) -> MRes<(StatusCode, Json<Value>)> {
    let id = token_of(&app.db.lock().unwrap(), &h)?.id;
    let buf = {
        let _slot = mac::take_upload(&id)?;
        let read = crate::api::read_capped(
            &app,
            &mac::UPLOADS,
            body,
            mac::MAX_SEALED_FILE,
            "A result can be at most 25 MB.",
        );
        tokio::time::timeout(Duration::from_secs(mac::UPLOAD_SECS), read)
            .await
            .map_err(|_| {
                MacErr::Api(err(
                    StatusCode::REQUEST_TIMEOUT,
                    "request_timeout",
                    "The upload took too long. Try again.",
                ))
            })??
            .0
    };
    computer(&app, &app.db.lock().unwrap(), &h, &method, &uri, &buf)?;
    Ok((
        StatusCode::CREATED,
        mac::upload(&app, &id, false, &h, Body::from(buf)).await?,
    ))
}

async fn computer_download(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Response> {
    let me = computer(&app, &app.db.lock().unwrap(), &h, &method, &uri, b"")?;
    mac::download(&app, &me.id, &id).await
}

// ---------- the log ----------

fn log_json(c: &Connection, ws: Option<&str>) -> rusqlite::Result<Vec<Value>> {
    c.prepare(
        "SELECT at, ws, computer, name, id, action, size, status, reason, back FROM reach_log
         WHERE ?1 IS NULL OR ws=?1 ORDER BY seq DESC LIMIT 200",
    )?
    .query_map([ws], |r| {
        Ok(json!({"at": fmt_time(r.get(0)?), "workspace": r.get::<_, String>(1)?,
            "computer": r.get::<_, String>(2)?, "name": r.get::<_, String>(3)?, "id": r.get::<_, String>(4)?,
            "action": r.get::<_, String>(5)?, "size": r.get::<_, i64>(6)?, "status": r.get::<_, String>(7)?,
            "reason": r.get::<_, Option<String>>(8)?, "back": r.get::<_, Option<i64>>(9)?}))
    })?
    .collect()
}

async fn ws_log(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    Ok(Json(json!({"items": log_json(&c, Some(&ws))?})))
}

/// `GET /admin/api/reach`: every reach computer and the log, for the relay admin.
async fn admin_list(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    Ok(Json(
        json!({"computers": list_json(&c, None)?, "log": log_json(&c, None)?}),
    ))
}

async fn admin_remove(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    let Some((r, _)) = row(&c, &id)? else {
        return Err(not_found("No such reach computer."));
    };
    remove(&c, &id)?;
    crate::webapp::history(
        &c,
        "reach",
        "admin",
        &format!("Reach computer {} was removed", r.name),
    );
    drop(c);
    app.notify.notify_waiters();
    Ok(Json(json!({"removed": id})))
}
