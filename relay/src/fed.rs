//! Relay partners, part 3: signed and sealed texts between partner relays (ORCH-3385, contracts/relay-partners.md
//! section 9).
//!
//! `POST /fed/v1/deliver` takes up to 50 items from a partner. The call is signed (RFC 9421, `fedwire`), every item
//! is sealed to our box key (HPKE). An item is stored for good (`fed_inbox`) in the same database step as its
//! duplicate check (`fed_seen`), so `accepted` means stored and the same id again is `duplicate`. Answers are
//! signed and bound to the call, so a proxy that ends TLS can neither read nor fake them.
//!
//! Sending: `queue_in` seals a text to the partner's box key and keeps it in `fed_outbox`; the pusher sends it,
//! and tries again after 1 min, 5 min, 30 min, 2 h, then every 6 h, and gives up after 6 days.
//!
//! Which workspaces may talk is `fedlinks` (ORCH-3386): it checks the link and the workspace signature of every item
//! taken here, which then becomes an ordinary message of our workspace in the same database step; `fed_inbox` keeps
//! only its line for the limits, never a second copy of the text. A text that ends without being delivered is told to
//! its sender (`tell_senders`). The audit log (`fed_log`) gets one line per item on both sides, never its content.
use crate::crypto;
use crate::error::*;
use crate::fedwire as w;
use crate::msgsig;
use crate::partners::{self, Me, Row};
use crate::state::AppState;
use crate::util::*;
use axum::extract::{DefaultBodyLimit, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::post;
use axum::Router;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Map, Value};

pub const DELIVER_PATH: &str = "/fed/v1/deliver";
/// One call: at most 1 MiB and 50 items.
pub const MAX_CALL: usize = 1024 * 1024;
pub const MAX_ITEMS: usize = 50;
/// One opened item at most 64 KiB (so its sealed form at most that + 16).
pub const MAX_ITEM: usize = 64 * 1024;
/// Calls a minute of one partner, and calls of one partner at the same time.
pub const CALLS_PER_PARTNER_MINUTE: u32 = 120;
pub const PARALLEL_PER_PARTNER: usize = 2;
/// Stored, not yet read items: per partner and over all partners.
pub const INBOX_ITEMS_PER_PARTNER: i64 = 10_000;
pub const INBOX_BYTES_PER_PARTNER: i64 = 100 * 1024 * 1024;
pub const INBOX_BYTES_ALL: i64 = 500 * 1024 * 1024;
/// A call's time may be this far off our clock (seconds); a nonce is kept longer than any call can be valid.
pub const CALL_SKEW_S: i64 = 300;
pub const NONCE_KEEP_S: i64 = 900;
/// An item older than 7 days is refused; seen ids are kept 14 days; the sender gives up after 6 days.
pub const ITEM_MAX_AGE_MS: i64 = 7 * 86400 * 1000;
pub const SEEN_KEEP_S: i64 = 14 * 86400;
pub const GIVE_UP_S: i64 = 6 * 86400;
/// Received items are kept 90 days.
pub const INBOX_KEEP_S: i64 = 90 * 86400;
/// Waits after a failed call, then the last one again until the sender gives up.
pub const RETRY_S: [i64; 5] = [60, 300, 1800, 7200, 21600];
const MAX_ANSWER: usize = 256 * 1024;
/// The pusher looks for due items this often (seconds); one push of a partner makes at most this many calls
/// (well under the receiver's 120 a minute), the rest waits for the next round.
pub const PUSH_EVERY: u64 = 30;
pub const CALLS_PER_PUSH: usize = 40;

// ------------------------------------------------------------------ database

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS fed_nonces(key_hash TEXT NOT NULL, nonce TEXT NOT NULL, at INTEGER NOT NULL,
            PRIMARY KEY(key_hash, nonce));
         CREATE INDEX IF NOT EXISTS fed_nonces_at ON fed_nonces(at);
         CREATE TABLE IF NOT EXISTS fed_seen(relay_id TEXT NOT NULL, item_id TEXT NOT NULL, ct_hash TEXT NOT NULL,
            at INTEGER NOT NULL, PRIMARY KEY(relay_id, item_id));
         CREATE INDEX IF NOT EXISTS fed_seen_at ON fed_seen(at);
         CREATE TABLE IF NOT EXISTS fed_inbox(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL,
            partner_id TEXT NOT NULL, relay_id TEXT NOT NULL, from_addr TEXT NOT NULL, to_addr TEXT NOT NULL,
            type TEXT NOT NULL, created_ms INTEGER NOT NULL, received_at INTEGER NOT NULL, size INTEGER NOT NULL,
            body BLOB NOT NULL, UNIQUE(relay_id, id));
         CREATE INDEX IF NOT EXISTS fed_inbox_partner ON fed_inbox(partner_id);
         CREATE TABLE IF NOT EXISTS fed_outbox(id TEXT PRIMARY KEY, partner_id TEXT NOT NULL,
            from_addr TEXT NOT NULL, to_addr TEXT NOT NULL, type TEXT NOT NULL, item BLOB NOT NULL,
            size INTEGER NOT NULL, tries INTEGER NOT NULL DEFAULT 0, next_at INTEGER NOT NULL,
            created_at INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'waiting', last_fail TEXT);
         CREATE INDEX IF NOT EXISTS fed_outbox_due ON fed_outbox(state, next_at);",
    )?;
    // the audit line of an item names its addresses and size (the columns exist since ORCH-3384)
    Ok(())
}

/// Drop what ran out (called from the partner sweep): old nonces, seen ids, received items; the outbox of removed
/// partners; given-up items after 7 days.
pub fn sweep(c: &Connection) -> rusqlite::Result<()> {
    expire_outbox(c)?;
    let t = now();
    c.execute("DELETE FROM fed_nonces WHERE at < ?1", [t - NONCE_KEEP_S])?;
    c.execute("DELETE FROM fed_seen WHERE at < ?1", [t - SEEN_KEEP_S])?;
    c.execute(
        "DELETE FROM fed_inbox WHERE received_at < ?1",
        [t - INBOX_KEEP_S],
    )?;
    let dropped: Vec<(String, String, String, String, String, i64)> = c
        .prepare(
            "SELECT o.id, o.partner_id, o.from_addr, o.to_addr, o.type, o.size FROM fed_outbox o
             LEFT JOIN partners p ON p.id=o.partner_id WHERE o.state='waiting' AND (p.id IS NULL OR p.state='removed')",
        )?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?)))?
        .collect::<Result<_, _>>()?;
    for (id, partner, from, to, typ, size) in dropped {
        end_item(c, &id, "partner_removed")?;
        log_item(
            c,
            &partner,
            "out",
            &typ,
            &from,
            &to,
            size,
            "dropped",
            "the partner was removed",
        );
    }
    c.execute(
        "DELETE FROM fed_outbox WHERE state='told' AND created_at < ?1",
        [t - GIVE_UP_S - 7 * 86400],
    )?;
    Ok(())
}

/// A waiting text ends without being delivered (`why` = a short code). `tell_senders` tells its sender. One that ended
/// while its call was under way (given up, partner removed) stays as it is, so its sender hears it once.
fn end_item(c: &Connection, id: &str, why: &str) -> rusqlite::Result<()> {
    c.execute(
        "UPDATE fed_outbox SET state='ended', last_fail=?2 WHERE id=?1 AND state='waiting'",
        params![id, why],
    )?;
    Ok(())
}

/// ORCH-3386: tell the sending workspace of every text that ended without being delivered (relay-made `control`
/// message, kept until it reads it). The outbox row changes in the same step, so a restart neither loses nor doubles
/// the notice. Given-up texts stay a few days for the partner's counts, the others leave the outbox.
pub fn tell_senders(app: &AppState, c: &Connection) -> rusqlite::Result<()> {
    type Ended = (String, Option<String>, String, String, String);
    let rows: Vec<Ended> = c
        .prepare(
            "SELECT id, msg_id, from_addr, state, COALESCE(last_fail,'') FROM fed_outbox WHERE state IN ('ended','gave_up')",
        )?
        .query_map([], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
        })?
        .collect::<Result<_, _>>()?;
    for (id, msg, from, state, why) in &rows {
        let tx = c.unchecked_transaction()?;
        let ws = from.split('@').next().unwrap_or("");
        if let Some(mid) = msg.as_deref().filter(|_| crate::store::ws_exists(&tx, ws)) {
            let why = if state == "gave_up" { "gave_up" } else { why };
            crate::store::system_message(
                &tx,
                &app.key,
                "admin",
                ws,
                "control",
                None,
                Some(mid),
                json!({"control": "partner_failed", "why": why}),
            )?;
        }
        if state == "gave_up" {
            tx.execute("UPDATE fed_outbox SET state='told' WHERE id=?1", [id])?;
        } else {
            tx.execute("DELETE FROM fed_outbox WHERE id=?1", [id])?;
        }
        tx.commit()?;
    }
    if !rows.is_empty() {
        app.notify.notify_waiters();
    }
    Ok(())
}

/// One audit line for an item: addresses, type, size and result, never its content.
#[allow(clippy::too_many_arguments)]
pub fn log_item(
    c: &Connection,
    partner: &str,
    dir: &str,
    typ: &str,
    from: &str,
    to: &str,
    size: i64,
    result: &str,
    why: &str,
) {
    let _ = c.execute(
        "INSERT INTO fed_log(at, partner, dir, from_addr, to_addr, type, size, result, why)
         VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9)",
        params![
            now(),
            partner,
            dir,
            (!from.is_empty()).then_some(from),
            (!to.is_empty()).then_some(to),
            typ,
            size,
            result,
            (!why.is_empty()).then_some(why)
        ],
    );
}

/// What waits for and from a partner (shown on its admin page).
pub fn counts(c: &Connection, partner: &str) -> Value {
    let n = |q: &str| -> i64 { c.query_row(q, [partner], |r| r.get(0)).unwrap_or(0) };
    json!({
        "outbox_waiting": n("SELECT COUNT(*) FROM fed_outbox WHERE partner_id=?1 AND state='waiting'"),
        "outbox_gave_up": n("SELECT COUNT(*) FROM fed_outbox WHERE partner_id=?1 AND state IN ('gave_up','told')"),
        "inbox_items": n("SELECT COUNT(*) FROM fed_inbox WHERE partner_id=?1"),
    })
}

// ------------------------------------------------------------------ addresses and items

fn id_ok(s: &str, prefix: &str, n: usize) -> bool {
    s.len() == prefix.len() + n
        && s.starts_with(prefix)
        && s[prefix.len()..]
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
}

/// `fx_` + 20 of `a-z0-9`.
pub fn item_id_ok(s: &str) -> bool {
    id_ok(s, "fx_", 20)
}

/// `ws_…@rl_…` with the given relay id.
pub fn addr_ok(s: &str, relay: &str) -> bool {
    match s.split_once('@') {
        Some((ws, rl)) => id_ok(ws, "ws_", 10) && rl == relay,
        None => false,
    }
}

pub const ITEM_FIELDS: [&str; 8] = [
    "v",
    "type",
    "id",
    "from",
    "to",
    "created_ms",
    "reply_to",
    "envelope",
];

/// Read an opened item (section 9.2) for a call from `from_relay` to `to_relay` under the wire id `id`.
/// Err = the per-item refusal code.
pub fn read_item(
    plain: &[u8],
    id: &str,
    from_relay: &str,
    to_relay: &str,
    now_ms: i64,
) -> Result<Map<String, Value>, &'static str> {
    if plain.len() > MAX_ITEM {
        return Err("bad_item");
    }
    let m = msgsig::read_strict_json(plain).map_err(|_| "bad_item")?;
    if m.len() != ITEM_FIELDS.len() || !ITEM_FIELDS.iter().all(|f| m.contains_key(*f)) {
        return Err("bad_item");
    }
    let s = |k: &str| m[k].as_str().unwrap_or("");
    if m["v"] != json!(1) || m["id"].as_str() != Some(id) {
        return Err("bad_item");
    }
    let created = m["created_ms"]
        .as_i64()
        .filter(|t| *t >= 0)
        .ok_or("bad_item")?;
    if !m["envelope"].is_object() {
        return Err("bad_item");
    }
    match &m["reply_to"] {
        Value::Null => {}
        Value::String(r) if item_id_ok(r) => {}
        _ => return Err("bad_item"),
    }
    if !addr_ok(s("from"), from_relay) || !addr_ok(s("to"), to_relay) {
        return Err("wrong_address");
    }
    if s("type") != "text" {
        return Err("type_not_allowed");
    }
    if created < now_ms - ITEM_MAX_AGE_MS || created > now_ms + CALL_SKEW_S * 1000 {
        return Err("too_old");
    }
    Ok(m)
}

// ------------------------------------------------------------------ receiving: POST /fed/v1/deliver

pub fn router() -> Router<AppState> {
    Router::new()
        .route(DELIVER_PATH, post(deliver))
        .layer(DefaultBodyLimit::max(MAX_CALL))
}

fn plain(status: StatusCode, code: &'static str, m: &str) -> Response {
    partners::refuse(status, code, m).into_response()
}

/// One header, exactly once; None when missing or sent more than once.
fn one<'a>(h: &'a HeaderMap, name: &str) -> Option<&'a str> {
    let mut it = h.get_all(name).iter();
    let v = it.next()?;
    if it.next().is_some() {
        return None;
    }
    v.to_str().ok()
}

/// A signed answer (section 9.1): bound to the call by its `Signature` member value.
fn signed(me: &Me, call_sig: &str, status: StatusCode, body: Value) -> Response {
    let bytes = body.to_string().into_bytes();
    let digest = w::content_digest(&bytes);
    let p = w::params(
        w::ANSWER_COMPONENTS,
        now(),
        &w::new_nonce(),
        &msgsig::key_id(&me.sign_public),
        w::TAG_ANSWER,
    );
    let sig = w::sign_base(
        &me.sign,
        &w::answer_base(status.as_u16(), &digest, call_sig, &p),
    );
    let mut r = (status, bytes).into_response();
    let h = r.headers_mut();
    h.insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("application/json"),
    );
    let mut put = |k: &'static str, v: String| {
        if let Ok(v) = HeaderValue::from_str(&v) {
            h.insert(k, v);
        }
    };
    put("content-digest", digest);
    put("signature-input", format!("fed={p}"));
    put("signature", format!("fed={}", w::sig_value(&sig)));
    r
}

fn err_body(code: &str, m: &str) -> Value {
    json!({"error": code, "message": m})
}

/// Calls of one partner in flight (per relay, so two test relays in one process do not share it).
fn in_flight() -> &'static std::sync::Mutex<std::collections::HashMap<(String, String), usize>> {
    static M: std::sync::OnceLock<
        std::sync::Mutex<std::collections::HashMap<(String, String), usize>>,
    > = std::sync::OnceLock::new();
    M.get_or_init(Default::default)
}

struct Flight((String, String));
impl Drop for Flight {
    fn drop(&mut self) {
        let mut m = in_flight().lock().unwrap_or_else(|e| e.into_inner());
        if let Some(n) = m.get_mut(&self.0) {
            *n = n.saturating_sub(1);
            if *n == 0 {
                m.remove(&self.0);
            }
        }
    }
}

fn take_flight(relay: &str, partner: &str) -> Option<Flight> {
    let k = (relay.to_string(), partner.to_string());
    let mut m = in_flight().lock().unwrap_or_else(|e| e.into_inner());
    let n = m.entry(k.clone()).or_insert(0);
    if *n >= PARALLEL_PER_PARTNER {
        return None;
    }
    *n += 1;
    Some(Flight(k))
}

static PARTNER_CALLS: std::sync::OnceLock<partners::Minutes> = std::sync::OnceLock::new();

/// Live partners whose signing key has this key id (several only by a collision: the signature decides).
fn partners_by_keyid(app: &AppState, c: &Connection, keyid: &str) -> rusqlite::Result<Vec<Row>> {
    let ids: Vec<(String, Vec<u8>)> = c
        .prepare("SELECT id, sign_key FROM partners WHERE state!='removed'")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<Result<_, _>>()?;
    let mut out = vec![];
    for (id, key) in ids {
        if msgsig::key_id(&key) == keyid {
            if let Some(r) = partners::get_row(c, &app.key, &id)? {
                out.push(r);
            }
        }
    }
    Ok(out)
}

async fn deliver(State(app): State<AppState>, req: axum::extract::Request) -> Response {
    let relay = app.cfg.public_url.clone();
    let (parts, body) = req.into_parts();
    let h = &parts.headers;
    // 1. the one way to call: no query, JSON, the signature headers of the one profile. The body is read only
    //    after the signature checked (it covers the Content-Digest header), so a stranger's upload is never kept.
    if parts.uri.query().is_some() {
        return plain(
            StatusCode::BAD_REQUEST,
            "bad_field",
            "No query on this route.",
        );
    }
    if one(h, "content-type") != Some("application/json") {
        return plain(
            StatusCode::UNSUPPORTED_MEDIA_TYPE,
            "bad_type",
            "The body must be application/json.",
        );
    }
    let Some(digest) = one(h, "content-digest").map(str::to_string) else {
        return plain(
            StatusCode::BAD_REQUEST,
            "bad_digest",
            "Content-Digest is missing.",
        );
    };
    let Some(sh) = one(h, "signature-input")
        .zip(one(h, "signature"))
        .and_then(|(i, s)| w::read_sig_headers(i, s, w::CALL_COMPONENTS, w::TAG_CALL))
    else {
        return plain(
            StatusCode::UNAUTHORIZED,
            "bad_signature",
            "The call is not signed the one way.",
        );
    };
    let base = w::call_base(
        "POST",
        &w::authority_of(&relay),
        DELIVER_PATH,
        &digest,
        &sh.params,
    );
    // 2. a partner with that key, not blocked, readable card, the signature checks with the pinned key
    let row = {
        let c = app.db.lock().unwrap();
        let rows = match partners_by_keyid(&app, &c, &sh.keyid) {
            Ok(r) => r,
            Err(e) => return internal(e).into_response(),
        };
        let mut hit = None;
        for r in rows {
            if r.card.is_none() {
                partners::log_unsigned(&c, &r.id, "deliver", "their stored card cannot be read");
                continue;
            }
            if partners::blocked_at(&c, &r.sign_key)
                .ok()
                .flatten()
                .is_some()
            {
                partners::log_unsigned(&c, &r.id, "deliver", "blocked key");
                continue;
            }
            if w::verify_base(&r.sign_key, &base, &sh.sig) {
                hit = Some(r);
                break;
            }
            partners::log_unsigned(&c, &r.id, "deliver", "signature does not match their code");
        }
        let Some(row) = hit else {
            return plain(
                StatusCode::UNAUTHORIZED,
                "unknown_key",
                "The signature does not match a partner of this relay.",
            );
        };
        // 3. its time (free, so an old captured call never counts against the partner)
        if (sh.created - now()).abs() > CALL_SKEW_S {
            partners::log_unsigned(&c, &row.id, "deliver", "clock");
            return plain(
                StatusCode::UNAUTHORIZED,
                "clock",
                &format!(
                    "The clocks of the two relays differ by more than 5 minutes (our time: {} s).",
                    now()
                ),
            );
        }
        // 4. the partner's call rate, before anything is written
        if !partners::window(&PARTNER_CALLS, &relay, &row.id, 1, CALLS_PER_PARTNER_MINUTE) {
            partners::log_unsigned(&c, &row.id, "deliver", "too many calls a minute");
            return plain(
                StatusCode::TOO_MANY_REQUESTS,
                "busy",
                "Too many calls from your relay this minute.",
            );
        }
        row
    };
    // 5. the body (at most 1 MiB, counted while reading) and its digest
    let Ok(body) = axum::body::to_bytes(body, MAX_CALL).await else {
        return plain(
            StatusCode::PAYLOAD_TOO_LARGE,
            "too_big",
            "The call is bigger than 1 MiB.",
        );
    };
    if digest != w::content_digest(&body) {
        return plain(
            StatusCode::BAD_REQUEST,
            "bad_digest",
            "Content-Digest does not match the body.",
        );
    }
    let me = {
        let c = app.db.lock().unwrap();
        // 6. a nonce once (kept in the database, so a restart does not open a replay)
        let fresh = c
            .execute(
                "INSERT INTO fed_nonces(key_hash, nonce, at) VALUES(?1,?2,?3) ON CONFLICT DO NOTHING",
                params![sha256_hex(&row.sign_key), sh.nonce, now()],
            )
            .unwrap_or(0)
            == 1;
        if !fresh {
            partners::log(
                &c,
                Some(&row.id),
                "in",
                "deliver",
                "refused",
                "replayed call",
            );
            return plain(
                StatusCode::UNAUTHORIZED,
                "replay",
                "This call was already received.",
            );
        }
        match partners::me(&app, &c) {
            Ok(m) => m,
            Err(e) => return e.into_response(),
        }
    };
    // From here every answer is signed and bound to the call.
    let answer = |status: StatusCode, code: &str, m: &str| {
        signed(&me, &sh.sig_value, status, err_body(code, m))
    };
    let Some(_flight) = take_flight(&relay, &row.id) else {
        return answer(
            StatusCode::TOO_MANY_REQUESTS,
            "busy",
            "Too many calls from your relay at once.",
        );
    };
    // 7. the partner may send now (read again in the same step as the store), 8. the body
    let res = {
        let c = app.db.lock().unwrap();
        take_items(&app, &c, &me, &row, &body)
    };
    match res {
        Ok(results) => {
            app.notify.notify_waiters(); // our workspaces have something to read
            answer_ok(&me, &sh.sig_value, results)
        }
        Err((status, code)) => {
            let c = app.db.lock().unwrap();
            partners::log(&c, Some(&row.id), "in", "deliver", "refused", code);
            let m = match code {
                "not_active" => "Both admins have not confirmed yet.",
                "paused" => "The partnership is paused.",
                _ => "The call body does not follow the contract.",
            };
            answer(status, code, m)
        }
    }
}

fn answer_ok(me: &Me, call_sig: &str, results: Vec<Value>) -> Response {
    signed(me, call_sig, StatusCode::OK, json!({"results": results}))
}

/// Per-item log lines of one call that are not `delivered`: the first few each, then one line for the rest, so a
/// partner cannot push other partners' lines out of the log.
pub const LOG_REFUSED_PER_CALL: usize = 5;

/// What the inbox holds now, counted once per call and kept up to date while items are stored.
struct Room {
    items: i64,
    bytes: i64,
    all: i64,
}

/// Read the call body and take each item, all in one database step. Err = a refusal of the whole call.
fn take_items(
    app: &AppState,
    c: &Connection,
    me: &Me,
    row: &Row,
    body: &[u8],
) -> Result<Vec<Value>, (StatusCode, &'static str)> {
    // the partner's state now, not as it was when the signature was checked
    let state: Option<(String, i64, i64)> = c
        .query_row(
            "SELECT state, paused_us, paused_them FROM partners WHERE id=?1",
            [&row.id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()
        .unwrap_or(None);
    match state {
        Some((s, _, _)) if s != "active" => return Err((StatusCode::FORBIDDEN, "not_active")),
        Some((_, us, them)) if us != 0 || them != 0 => {
            return Err((StatusCode::FORBIDDEN, "paused"))
        }
        Some(_) => {}
        None => return Err((StatusCode::FORBIDDEN, "not_active")),
    }
    let bad = |code| (StatusCode::UNPROCESSABLE_ENTITY, code);
    let m = msgsig::read_strict_json(body).map_err(|_| bad("bad_json"))?;
    if m.len() != 4 || m.get("v") != Some(&json!(1)) {
        return Err(bad("bad_field"));
    }
    let from = m
        .get("from_relay")
        .and_then(Value::as_str)
        .ok_or(bad("bad_field"))?;
    let to = m
        .get("to_relay")
        .and_then(Value::as_str)
        .ok_or(bad("bad_field"))?;
    if from != row.relay_id || to != me.relay_id {
        return Err(bad("wrong_relay"));
    }
    let items = m
        .get("items")
        .and_then(Value::as_array)
        .ok_or(bad("bad_field"))?;
    if items.is_empty() {
        return Err(bad("bad_field"));
    }
    if items.len() > MAX_ITEMS {
        return Err(bad("too_many"));
    }
    let mut wire = vec![];
    for it in items {
        let o = it.as_object().ok_or(bad("bad_field"))?;
        let s = |k: &str| o.get(k).and_then(Value::as_str).unwrap_or("");
        if o.len() != 3 || !item_id_ok(s("id")) {
            return Err(bad("bad_field"));
        }
        let enc = msgsig::b64url_decode_strict(s("enc"))
            .and_then(|e| <[u8; 32]>::try_from(e).ok())
            .ok_or(bad("bad_field"))?;
        let ct = msgsig::b64url_decode_strict(s("ct")).ok_or(bad("bad_field"))?;
        if ct.len() > MAX_ITEM + 16 {
            return Err(bad("bad_field"));
        }
        wire.push((s("id").to_string(), enc, ct));
    }
    let info = w::item_info(from, to, &crate::relaycard::box_key_id(&me.box_public));
    let now_ms = partners::now_ms();
    let busy_all = |e: rusqlite::Error| {
        tracing::error!("fed deliver: {e}");
        (StatusCode::SERVICE_UNAVAILABLE, "busy")
    };
    let mut room = c
        .query_row(
            "SELECT COALESCE(SUM(f.partner_id=?1),0), COALESCE(SUM(CASE WHEN f.partner_id=?1 THEN f.size END),0),
                    COALESCE(SUM(f.size),0)
             FROM messages m JOIN fed_inbox f ON f.msg_id=m.id WHERE m.acked_at IS NULL",
            [&row.id],
            |r| {
                Ok(Room {
                    items: r.get(0)?,
                    bytes: r.get(1)?,
                    all: r.get(2)?,
                })
            },
        )
        .map_err(busy_all)?;
    // one transaction per call: one commit, and a failure leaves nothing half stored
    let tx = c.unchecked_transaction().map_err(busy_all)?;
    let mut out = Vec::with_capacity(wire.len());
    let mut lines = 0usize;
    let mut left_out = 0usize;
    for (id, enc, ct) in &wire {
        let t = take_one(
            app,
            &tx,
            row,
            &me.box_secret,
            &info,
            from,
            to,
            id,
            enc,
            ct,
            now_ms,
            &mut room,
        )
        .map_err(busy_all)?;
        let (res, why) = match t {
            Taken::Stored(from, to, size) => {
                log_item(
                    &tx,
                    &row.id,
                    "in",
                    "text",
                    &from,
                    &to,
                    size,
                    "delivered",
                    "",
                );
                out.push(json!({"id": id, "result": "accepted"}));
                continue;
            }
            Taken::Duplicate(other) => {
                out.push(json!({"id": id, "result": "duplicate"}));
                (
                    "duplicate",
                    if other {
                        "the same id with other content"
                    } else {
                        ""
                    },
                )
            }
            Taken::Busy => {
                out.push(json!({"id": id, "result": "busy"}));
                ("busy", "inbox full")
            }
            Taken::Refused(code) => {
                out.push(json!({"id": id, "result": "refused", "error": code}));
                ("refused", code)
            }
        };
        if lines < LOG_REFUSED_PER_CALL {
            log_item(
                &tx,
                &row.id,
                "in",
                "text",
                "",
                "",
                ct.len() as i64,
                res,
                why,
            );
            lines += 1;
        } else {
            left_out += 1;
        }
    }
    if left_out > 0 {
        partners::log(
            &tx,
            Some(&row.id),
            "in",
            "text",
            "refused",
            &format!("{left_out} more items of this call not delivered (not written one by one)"),
        );
    }
    let _ = tx.execute(
        "UPDATE partners SET last_ok_at=?2 WHERE id=?1",
        params![row.id, now()],
    );
    tx.commit().map_err(busy_all)?;
    Ok(out)
}

enum Taken {
    /// stored for good: from, to, size
    Stored(String, String, i64),
    /// seen before; true when the ciphertext differs
    Duplicate(bool),
    Busy,
    Refused(&'static str),
}

/// One item inside the call's transaction.
#[allow(clippy::too_many_arguments)]
fn take_one(
    app: &AppState,
    c: &Connection,
    row: &Row,
    box_secret: &[u8; 32],
    info: &[u8],
    from: &str,
    to: &str,
    id: &str,
    enc: &[u8; 32],
    ct: &[u8],
    now_ms: i64,
    room: &mut Room,
) -> rusqlite::Result<Taken> {
    let ct_hash = sha256_hex(ct);
    let seen: Option<String> = c
        .query_row(
            "SELECT ct_hash FROM fed_seen WHERE relay_id=?1 AND item_id=?2",
            params![row.relay_id, id],
            |r| r.get(0),
        )
        .optional()?;
    if let Some(h) = seen {
        return Ok(Taken::Duplicate(h != ct_hash));
    }
    let Some(plain) = w::open(box_secret, enc, info, &w::item_aad(from, to, id), ct) else {
        return Ok(Taken::Refused("bad_seal"));
    };
    let item = match read_item(&plain, id, from, to, now_ms) {
        Ok(m) => m,
        Err(code) => return Ok(Taken::Refused(code)),
    };
    let s = |k: &str| item[k].as_str().unwrap_or("").to_string();
    let size = plain.len() as i64;
    if room.items >= INBOX_ITEMS_PER_PARTNER
        || room.bytes + size > INBOX_BYTES_PER_PARTNER
        || room.all + size > INBOX_BYTES_ALL
    {
        return Ok(Taken::Busy);
    }
    // ORCH-3386: our own link, the workspace's signature, a plain text, the day's limits
    let (msg, signed_digest, link) = match crate::fedlinks::receive(c, row, &item, now_ms)? {
        crate::fedlinks::Got::Take {
            msg,
            signed_digest,
            link,
        } => (msg, signed_digest, link),
        crate::fedlinks::Got::Duplicate => return Ok(Taken::Duplicate(false)),
        crate::fedlinks::Got::Busy => return Ok(Taken::Busy),
        crate::fedlinks::Got::Refused(code) => return Ok(Taken::Refused(code)),
    };
    // the duplicate check and the store are one step: `accepted` means stored for good
    let n = c.execute(
        "INSERT INTO fed_seen(relay_id, item_id, ct_hash, at) VALUES(?1,?2,?3,?4) ON CONFLICT DO NOTHING",
        params![row.relay_id, id, ct_hash, now()],
    )?;
    if n == 0 {
        return Ok(Taken::Duplicate(false));
    }
    let mid = msg["id"].as_str().unwrap_or("").to_string();
    let digest = sha256_hex(msg.to_string().as_bytes());
    crate::store::insert_message(c, &app.key, &msg, &digest)?;
    crate::signgate::mark(c, &mid, &signed_digest)?;
    c.execute(
        "INSERT INTO fed_inbox(id, partner_id, relay_id, from_addr, to_addr, type, created_ms, received_at, size, body,
            link, msg_id, digest) VALUES(?1,?2,?3,?4,?5,'text',?6,?7,?8,x'',?9,?10,?11)",
        params![
            id,
            row.id,
            row.relay_id,
            s("from"),
            s("to"),
            item["created_ms"].as_i64().unwrap_or(0),
            now(),
            size,
            link,
            mid,
            signed_digest
        ],
    )?;
    room.items += 1;
    room.bytes += size;
    room.all += size;
    Ok(Taken::Stored(s("from"), s("to"), size))
}

// ------------------------------------------------------------------ sending

fn outbox_aad(id: &str) -> String {
    format!("fed_outbox|{id}")
}

/// Queue a text for a partner's workspace inside the caller's transaction, with the message row it belongs to
/// (`fedlinks::send` checked the link): seals it to the partner's box key and stores it. Returns the item id.
pub fn queue_in(
    app: &AppState,
    c: &Connection,
    row: &Row,
    link: &crate::fedlinks::Link,
    msg_id: &str,
    envelope: &Value,
) -> Res<String> {
    let me = partners::me(app, c)?;
    let card = row
        .card
        .as_ref()
        .ok_or_else(|| conflict("Their stored card cannot be read."))?;
    let ws = |w: &Option<String>| w.clone().unwrap_or_default();
    let from = format!("{}@{}", ws(&link.local_ws), me.relay_id);
    let to = format!("{}@{}", ws(&link.remote_ws), row.relay_id);
    if !addr_ok(&from, &me.relay_id) || !addr_ok(&to, &row.relay_id) {
        return Err(invalid("Not a workspace id."));
    }
    let id = rand_id("fx_", 20);
    let item = json!({
        "v": 1, "type": "text", "id": id, "from": from, "to": to, "created_ms": partners::now_ms(),
        "reply_to": null, "envelope": envelope,
    });
    let plain = partners::compact(&ITEM_FIELDS, &item);
    if plain.len() > MAX_ITEM {
        return Err(too_large(
            "The text is too long for a partner's workspace (about 45 000 characters at most).",
        ));
    }
    let info = w::item_info(
        &me.relay_id,
        &row.relay_id,
        &crate::relaycard::box_key_id(&card.box_key),
    );
    let (enc, ct) = w::seal(
        &card.box_key,
        &info,
        &w::item_aad(&me.relay_id, &row.relay_id, &id),
        &plain,
        None,
    )
    .ok_or_else(|| conflict("Their box key cannot be used."))?;
    let wire =
        json!({"id": id, "enc": URL_SAFE_NO_PAD.encode(enc), "ct": URL_SAFE_NO_PAD.encode(&ct)})
            .to_string();
    c.execute(
        "INSERT INTO fed_outbox(id, partner_id, from_addr, to_addr, type, item, size, next_at, created_at, link, msg_id)
         VALUES(?1,?2,?3,?4,'text',?5,?6,?7,?7,?8,?9)",
        params![
            id,
            row.id,
            from,
            to,
            crypto::seal(&app.key, &outbox_aad(&id), wire.as_bytes()),
            wire.len() as i64,
            now(),
            link.id,
            msg_id
        ],
    )?;
    Ok(id)
}

/// Push a partner's due items now, in the background.
pub fn wake(app: &AppState, partner_id: &str) {
    let (app, id) = (app.clone(), partner_id.to_string());
    tokio::spawn(async move { push_partner(&app, &id).await });
}

/// Admin "Try again now": every waiting item of the partner is due now. Given-up ones stay given up: their sender was
/// told that they were not delivered (ORCH-3386).
pub fn retry_now(c: &Connection, partner_id: &str) -> rusqlite::Result<usize> {
    let n = c.execute(
        "UPDATE fed_outbox SET next_at=?2 WHERE partner_id=?1 AND state='waiting'",
        params![partner_id, now()],
    )?;
    partners::log(
        c,
        Some(partner_id),
        "admin",
        "retry",
        "ok",
        &format!("{n} items due now"),
    );
    Ok(n)
}

/// Push every partner that has due items (the pusher loop, and tests).
pub async fn push_due(app: &AppState) {
    let ids: Vec<String> = {
        let c = app.db.lock().unwrap();
        if let Err(e) = expire_outbox(&c).and_then(|_| tell_senders(app, &c)) {
            tracing::warn!("fed outbox: {e}");
        }
        c.prepare(
            "SELECT DISTINCT partner_id FROM fed_outbox WHERE state='waiting' AND next_at<=?1",
        )
        .and_then(|mut st| {
            st.query_map([now()], |r| r.get(0))?
                .collect::<Result<_, _>>()
        })
        .unwrap_or_default()
    };
    // partners side by side: a slow one does not hold up the others
    futures_util::future::join_all(ids.iter().map(|id| push_partner(app, id))).await;
}

/// Items still waiting 6 days after they were queued are given up, also while the partner is paused or cannot be
/// reached at all (a later try would only be refused as too old).
pub fn expire_outbox(c: &Connection) -> rusqlite::Result<()> {
    let old: Vec<(String, String, String, String, i64)> = c
        .prepare(
            "SELECT id, partner_id, from_addr, to_addr, size FROM fed_outbox WHERE state='waiting' AND created_at <= ?1",
        )?
        .query_map([now() - GIVE_UP_S], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)))?
        .collect::<Result<_, _>>()?;
    for (id, partner, from, to, size) in old {
        c.execute("UPDATE fed_outbox SET state='gave_up' WHERE id=?1", [&id])?;
        log_item(
            c,
            &partner,
            "out",
            "text",
            &from,
            &to,
            size,
            "gave_up",
            "not delivered within 6 days",
        );
    }
    Ok(())
}

/// The pusher loop (started once from main).
pub fn spawn(app: AppState) {
    tokio::spawn(async move {
        loop {
            push_due(&app).await;
            tokio::time::sleep(std::time::Duration::from_secs(PUSH_EVERY)).await;
        }
    });
}

/// Partners being pushed now (one push per partner at a time).
fn pushing() -> &'static std::sync::Mutex<std::collections::HashSet<(String, String)>> {
    static M: std::sync::OnceLock<std::sync::Mutex<std::collections::HashSet<(String, String)>>> =
        std::sync::OnceLock::new();
    M.get_or_init(Default::default)
}

struct Pushing((String, String));
impl Drop for Pushing {
    fn drop(&mut self) {
        pushing()
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .remove(&self.0);
    }
}

struct Batch {
    body: Vec<u8>,
    ids: Vec<String>,
    meta: std::collections::HashMap<String, (String, String, i64)>,
}

/// What came back of one call.
enum Outcome {
    /// a signed 200: the per-item results
    Results(Vec<Value>),
    /// a signed refusal of the whole call that will not change by itself (bad body): code
    Final(String),
    /// anything else: try again later (why, Retry-After seconds)
    Later(String, Option<i64>),
}

pub async fn push_partner(app: &AppState, partner_id: &str) {
    let key = (app.cfg.public_url.clone(), partner_id.to_string());
    if !pushing()
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .insert(key.clone())
    {
        return;
    }
    let _guard = Pushing(key);
    let mut one_by_one = false;
    for _ in 0..CALLS_PER_PUSH {
        let Some((batch, me_relay, origin, keys)) = next_batch(app, partner_id, one_by_one) else {
            return;
        };
        let out = call(app, &origin, &batch.body, &keys).await;
        let c = app.db.lock().unwrap();
        let _ = me_relay;
        match out {
            Outcome::Results(results) => {
                let _ = c.execute(
                    "UPDATE partners SET last_ok_at=?2, last_fail=NULL WHERE id=?1",
                    params![partner_id, now()],
                );
                let mut answered = std::collections::HashSet::new();
                for r in &results {
                    let Some(id) = r["id"].as_str() else { continue };
                    let Some((from, to, size)) = batch.meta.get(id) else {
                        continue;
                    };
                    if !answered.insert(id.to_string()) {
                        continue;
                    }
                    match r["result"].as_str().unwrap_or("") {
                        "accepted" | "duplicate" => {
                            let _ = c.execute("DELETE FROM fed_outbox WHERE id=?1", [id]);
                            let res = if r["result"] == "accepted" {
                                "delivered"
                            } else {
                                "duplicate"
                            };
                            log_item(&c, partner_id, "out", "text", from, to, *size, res, "");
                        }
                        "refused" => {
                            let code = partners::peer_code(r).to_string();
                            let _ = end_item(&c, id, &code);
                            log_item(
                                &c, partner_id, "out", "text", from, to, *size, "refused", &code,
                            );
                        }
                        _ => {
                            answered.remove(id);
                        }
                    }
                }
                if let Err(e) = tell_senders(app, &c) {
                    tracing::warn!("fed outbox: {e}");
                }
                let left: Vec<&String> = batch
                    .ids
                    .iter()
                    .filter(|i| !answered.contains(*i))
                    .collect();
                if !left.is_empty() {
                    for id in left {
                        reschedule(&c, partner_id, id, "their relay is busy", None);
                    }
                    return;
                }
            }
            Outcome::Final(code) if batch.ids.len() > 1 => {
                // one item may be the cause: send them one by one
                drop(c);
                let _ = code;
                one_by_one = true;
                continue;
            }
            Outcome::Final(code) => {
                // A refusal of the whole call can be a version or a bug on either side, the same for every
                // item: the item waits and is tried again (and given up after 6 days), it is never deleted.
                let why = format!("their relay refused the call ({code})");
                partners::log(&c, Some(partner_id), "out", "deliver", "failed", &why);
                for id in &batch.ids {
                    reschedule(&c, partner_id, id, &why, None);
                }
            }
            Outcome::Later(why, after) => {
                let _ = c.execute(
                    "UPDATE partners SET last_fail=?2 WHERE id=?1",
                    params![partner_id, why],
                );
                partners::log(&c, Some(partner_id), "out", "deliver", "failed", &why);
                for id in &batch.ids {
                    reschedule(&c, partner_id, id, &why, after);
                }
                return;
            }
        }
    }
}

/// The links of a partner a text may go out on now, as a JSON list. Texts of a link that is off on our side, or gone,
/// are taken out; texts of a link that waits (a pause, their side off) stay (ORCH-3386).
fn live_links(app: &AppState, c: &Connection, row: &Row) -> rusqlite::Result<String> {
    use crate::fedlinks::{of_partner, out_state, Out};
    let mut live = vec![];
    let mut keep = vec![];
    for l in of_partner(c, &row.id)? {
        match out_state(c, row, &l) {
            Out::Live => live.push(l.id),
            Out::Wait(_) => keep.push(l.id),
            Out::Stop(_) => {}
        }
    }
    keep.extend(live.iter().cloned());
    let off: Vec<(String, String, String, i64)> = c
        .prepare(
            "SELECT id, from_addr, to_addr, size FROM fed_outbox WHERE partner_id=?1 AND state='waiting'
             AND COALESCE(link,'') NOT IN (SELECT value FROM json_each(?2))",
        )?
        .query_map(params![row.id, json!(keep).to_string()], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
        })?
        .collect::<Result<_, _>>()?;
    for (id, from, to, size) in &off {
        end_item(c, id, "link_off")?;
        log_item(
            c,
            &row.id,
            "out",
            "text",
            from,
            to,
            *size,
            "stopped",
            "the link is off",
        );
    }
    if !off.is_empty() {
        tell_senders(app, c)?;
    }
    Ok(json!(live).to_string())
}

/// The next due items of a partner as one call body, with what the call needs.
#[allow(clippy::type_complexity)]
fn next_batch(
    app: &AppState,
    partner_id: &str,
    one_by_one: bool,
) -> Option<(
    Batch,
    String,
    String,
    (ed25519_dalek::SigningKey, [u8; 32], [u8; 32]),
)> {
    let c = app.db.lock().unwrap();
    let me = partners::me(app, &c).ok()?;
    let row = partners::get_row(&c, &app.key, partner_id).ok()??;
    if row.state != "active" {
        return None;
    }
    // also during a pause: a text whose link was switched off ends now, not when the pause does
    let live = live_links(app, &c, &row)
        .map_err(|e| tracing::warn!("fed links: {e}"))
        .ok()?;
    if row.paused_us {
        return None;
    }
    let origin = row.card.as_ref()?.origin.clone();
    let rows: Vec<(String, Vec<u8>, String, String, i64)> = c
        .prepare(
            "SELECT id, item, from_addr, to_addr, size FROM fed_outbox WHERE partner_id=?1 AND state='waiting'
             AND next_at<=?2 AND link IN (SELECT value FROM json_each(?4)) ORDER BY created_at, id LIMIT ?3",
        )
        .ok()?
        .query_map(
            params![partner_id, now(), if one_by_one { 1 } else { MAX_ITEMS as i64 }, live],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
        )
        .ok()?
        .collect::<Result<_, _>>()
        .ok()?;
    let mut items = vec![];
    let mut ids = vec![];
    let mut meta = std::collections::HashMap::new();
    let mut size = 200usize;
    for (id, sealed, from, to, sz) in rows {
        let Some(wire) = crypto::open(&app.key, &outbox_aad(&id), &sealed)
            .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
        else {
            let _ = end_item(&c, &id, "unreadable").and_then(|_| tell_senders(app, &c));
            log_item(
                &c,
                partner_id,
                "out",
                "text",
                &from,
                &to,
                sz,
                "failed",
                "the stored item cannot be read",
            );
            continue;
        };
        if !items.is_empty() && size + sz as usize + 1 > MAX_CALL {
            break;
        }
        size += sz as usize + 1;
        items.push(wire);
        meta.insert(id.clone(), (from, to, sz));
        ids.push(id);
    }
    if items.is_empty() {
        return None;
    }
    let body = json!({"v": 1, "from_relay": me.relay_id, "to_relay": row.relay_id, "items": items})
        .to_string()
        .into_bytes();
    Some((
        Batch { body, ids, meta },
        me.relay_id.clone(),
        origin,
        (me.sign.clone(), me.sign_public, row.sign_key),
    ))
}

/// Send one signed call and check the signed answer.
async fn call(
    _app: &AppState,
    origin: &str,
    body: &[u8],
    keys: &(ed25519_dalek::SigningKey, [u8; 32], [u8; 32]),
) -> Outcome {
    let (sign, sign_public, theirs) = keys;
    let u = match partners::reachable(&format!("{origin}{DELIVER_PATH}")) {
        Ok(u) => u,
        Err(e) => return Outcome::Later(format!("not sent ({e})"), None),
    };
    let client = match partners::client_for(&u).await {
        Ok(c) => c,
        Err(e) => return Outcome::Later(format!("not sent ({e})"), None),
    };
    let digest = w::content_digest(body);
    let p = w::params(
        w::CALL_COMPONENTS,
        now(),
        &w::new_nonce(),
        &msgsig::key_id(sign_public),
        w::TAG_CALL,
    );
    let sig = w::sign_base(
        sign,
        &w::call_base("POST", &w::authority_of(origin), DELIVER_PATH, &digest, &p),
    );
    let call_sig = w::sig_value(&sig);
    let r = match client
        .post(u)
        .header("user-agent", "orch-relay")
        .header(header::CONTENT_TYPE, "application/json")
        .header("content-digest", &digest)
        .header("signature-input", format!("fed={p}"))
        .header("signature", format!("fed={call_sig}"))
        .body(body.to_vec())
        .send()
        .await
    {
        Ok(r) => r,
        Err(e) => {
            let why = if e.is_connect() {
                partners::NO_CONNECT.to_string()
            } else if e.is_timeout() {
                "no answer within 10 s".to_string()
            } else {
                "the connection broke off".to_string()
            };
            return Outcome::Later(why, None);
        }
    };
    let status = r.status().as_u16();
    let hs = r.headers().clone();
    let retry_after = hs
        .get(header::RETRY_AFTER)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<i64>().ok())
        .map(|s| s.clamp(0, RETRY_S[RETRY_S.len() - 1]));
    let answer = match partners::read_capped(r, MAX_ANSWER).await {
        Ok(b) => b,
        Err(e) => return Outcome::Later(e, retry_after),
    };
    let v: Value = serde_json::from_slice(&answer).unwrap_or(Value::Null);
    let code = partners::peer_code(&v).to_string();
    // Only a signed answer bound to this call counts; anything else is "no answer".
    if !answer_ok_for(&hs, status, &answer, &call_sig, theirs) {
        let why = match status {
            404 => "their relay no longer has you as a partner (404)".to_string(),
            _ => format!("their relay answered {status} {code} (not signed)"),
        };
        return Outcome::Later(why, retry_after);
    }
    match status {
        200 => match v["results"].as_array() {
            Some(a) => Outcome::Results(a.clone()),
            None => Outcome::Later("their answer has no results".into(), None),
        },
        400 | 413 | 415 | 422 => Outcome::Final(code),
        _ => Outcome::Later(
            format!("their relay refused it ({status} {code})"),
            retry_after,
        ),
    }
}

/// Is this answer signed by the partner's pinned key and bound to our call (section 9.1)?
pub fn answer_ok_for(
    h: &HeaderMap,
    status: u16,
    body: &[u8],
    call_sig: &str,
    theirs: &[u8; 32],
) -> bool {
    let digest = w::content_digest(body);
    if one(h, "content-digest") != Some(digest.as_str()) {
        return false;
    }
    let Some(sh) = one(h, "signature-input")
        .zip(one(h, "signature"))
        .and_then(|(i, s)| w::read_sig_headers(i, s, w::ANSWER_COMPONENTS, w::TAG_ANSWER))
    else {
        return false;
    };
    sh.keyid == msgsig::key_id(theirs)
        && (sh.created - now()).abs() <= CALL_SKEW_S
        && w::verify_base(
            theirs,
            &w::answer_base(status, &digest, call_sig, &sh.params),
            &sh.sig,
        )
}

/// Wait before the next try of an item, or give up after 6 days.
fn reschedule(c: &Connection, partner_id: &str, id: &str, why: &str, after: Option<i64>) {
    let Ok(Some((tries, created, from, to, size))) = c
        .query_row(
            "SELECT tries, created_at, from_addr, to_addr, size FROM fed_outbox WHERE id=?1",
            [id],
            |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, i64>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, i64>(4)?,
                ))
            },
        )
        .optional()
    else {
        return;
    };
    let t = now();
    if t - created >= GIVE_UP_S {
        let _ = c.execute(
            "UPDATE fed_outbox SET state='gave_up', last_fail=?2 WHERE id=?1",
            params![id, why],
        );
        log_item(
            c, partner_id, "out", "text", &from, &to, size, "gave_up", why,
        );
        return;
    }
    let base = RETRY_S[(tries as usize).min(RETRY_S.len() - 1)];
    // up to a tenth more, so many relays that failed together do not all come back in the same second
    let jitter = rand::Rng::gen_range(&mut rand::thread_rng(), 0..=base / 10);
    let wait = (base + jitter).max(after.unwrap_or(0));
    let _ = c.execute(
        "UPDATE fed_outbox SET tries=tries+1, next_at=?2, last_fail=?3 WHERE id=?1",
        params![id, t + wait, why],
    );
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn item_reading() {
        let a = "rl_aaaaaaaaaa";
        let b = "rl_bbbbbbbbbb";
        let id = "fx_aaaaaaaaaaaaaaaaaaaa";
        let ok = json!({"v":1,"type":"text","id":id,"from":format!("ws_0123456789@{a}"),"to":format!("ws_9876543210@{b}"),
            "created_ms": 1_000_000_000_000i64, "reply_to": null, "envelope": {"x": 1}});
        let now = 1_000_000_000_000i64;
        let bytes = partners::compact(&ITEM_FIELDS, &ok);
        assert!(read_item(&bytes, id, a, b, now).is_ok());
        assert_eq!(
            read_item(&bytes, id, b, a, now).unwrap_err(),
            "wrong_address"
        );
        assert_eq!(
            read_item(&bytes, "fx_bbbbbbbbbbbbbbbbbbbb", a, b, now).unwrap_err(),
            "bad_item"
        );
        assert_eq!(
            read_item(&bytes, id, a, b, now + ITEM_MAX_AGE_MS + 1).unwrap_err(),
            "too_old"
        );
        let mut task = ok.clone();
        task["type"] = json!("delegate");
        assert_eq!(
            read_item(&partners::compact(&ITEM_FIELDS, &task), id, a, b, now).unwrap_err(),
            "type_not_allowed"
        );
        let dup = br#"{"v":1,"v":1}"#;
        assert_eq!(read_item(dup, id, a, b, now).unwrap_err(), "bad_item");
    }
}
