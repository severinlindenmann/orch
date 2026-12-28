//! Relay partners, part 2: two relays connect (ORCH-3384, contracts/relay-partners.md sections 5-8).
//!
//! Admin A makes a one-time invite (24 h, five tries, only its hash is kept) and gives the invite text to admin B.
//! Relay B fetches A's card, checks it against the code and relay id in the invite, and sends a signed hello with
//! its own card. Both relays now hold a `waiting` partner. The two admins read their codes to each other on a call,
//! and each presses "The codes match" on their own page; each relay then sends a signed accept. A partner is
//! `active` only when both admins confirmed. Pause, resume and remove are signed state notes; their effect on our
//! side is at once and local, the note only tells the other side. Block keeps the partner's signing key on a list
//! that Remove and a new invite never lift.
//!
//! Nothing here carries messages or names a workspace: that is ORCH-3385/3386. Until a relay has an open invite or
//! a partner, every `/fed/v1/*` route answers `404`.
use crate::crypto;
use crate::error::*;
use crate::msgsig;
use crate::relaycard::{self, Card, Expect};
use crate::state::AppState;
use crate::util::*;
use axum::body::Bytes;
use axum::extract::{DefaultBodyLimit, Path, State};
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::IntoResponse;
use axum::routing::{get, post};
use axum::{Json, Router};
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use ed25519_dalek::Signer;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

pub const INVITE_PREFIX: &str = "orch-partner:1:";
/// An invite works once, for 24 hours, and dies after five failed tries.
pub const INVITE_TTL: i64 = 24 * 3600;
pub const INVITE_TRIES: i64 = 5;
/// A partner that is still `waiting` after 24 hours is dropped ("Not accepted").
pub const WAITING_TTL: i64 = 24 * 3600;
/// Statements carry their time; more than five minutes off is refused (`clock`).
pub const CLOCK_SKEW_MS: i64 = 300_000;
/// Body cap of every `/fed/v1/*` call in this part.
pub const MAX_FED_BODY: usize = 16 * 1024;
const MAX_ANSWER: usize = 64 * 1024;
const MAX_LABEL: usize = 80;
const TIMEOUT: std::time::Duration = std::time::Duration::from_secs(10);

pub const HELLO_FIELDS: [&str; 8] = [
    "v",
    "type",
    "invite_id",
    "a_relay_id",
    "a_sign_key",
    "b_card_sha256",
    "created_ms",
    "nonce",
];
pub const ACCEPT_FIELDS: [&str; 9] = [
    "v",
    "type",
    "conn_id",
    "invite_id",
    "from_relay",
    "to_relay",
    "a_card_sha256",
    "b_card_sha256",
    "created_ms",
];
pub const STATE_FIELDS: [&str; 7] = [
    "v",
    "type",
    "conn_id",
    "from_relay",
    "to_relay",
    "state",
    "created_ms",
];
pub const NOTE_STATES: [&str; 3] = ["paused", "resumed", "removed"];

/// Test relays only: `ORCH_RELAY_TEST_PARTNER_LOOPBACK=1` lets a relay serve a card for, and talk to, an
/// `http://127.0.0.1:<port>` address, so two relays on one machine can be partners in a test. Read once; a real
/// relay never sets it.
pub fn test_loopback() -> bool {
    static ON: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    *ON.get_or_init(|| {
        let on = std::env::var("ORCH_RELAY_TEST_PARTNER_LOOPBACK").as_deref() == Ok("1");
        if on {
            tracing::warn!("relay partners may use http://127.0.0.1 (test relay only)");
        }
        on
    })
}

fn b64(b: &[u8]) -> String {
    URL_SAFE_NO_PAD.encode(b)
}

fn sha_b64(b: &[u8]) -> String {
    b64(&Sha256::digest(b))
}

pub(crate) fn now_ms() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis() as i64)
        .unwrap_or(0)
}

/// Compact JSON in the given field order (the signed bytes of a statement).
pub fn compact(fields: &[&str], v: &Value) -> Vec<u8> {
    let mut out = b"{".to_vec();
    for (i, f) in fields.iter().enumerate() {
        if i > 0 {
            out.push(b',');
        }
        out.extend(serde_json::to_vec(f).unwrap_or_default());
        out.push(b':');
        out.extend(serde_json::to_vec(&v[*f]).unwrap_or_default());
    }
    out.push(b'}');
    out
}

/// Why a statement is refused; `code()` is the contract's code.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum StmtError {
    BadJson,
    BadField(&'static str),
    BadSignature,
}

impl StmtError {
    pub fn code(&self) -> &'static str {
        match self {
            StmtError::BadJson => "bad_json",
            StmtError::BadField(_) => "bad_field",
            StmtError::BadSignature => "bad_signature",
        }
    }
}

/// Read signed statement bytes: strict JSON, exactly `fields`, `v` = 1, `type` = `typ`, then the signature by
/// `key` under `purpose`. Field values are checked by the caller after this.
pub fn read_statement(
    bytes: &[u8],
    sig: &[u8],
    key: &[u8; 32],
    purpose: &str,
    typ: &str,
    fields: &[&str],
) -> Result<Map<String, Value>, StmtError> {
    if bytes.len() > MAX_FED_BODY {
        return Err(StmtError::BadField("size"));
    }
    let m = msgsig::read_strict_json(bytes).map_err(|_| StmtError::BadJson)?;
    if m.len() != fields.len() || fields.iter().any(|f| !m.contains_key(*f)) {
        return Err(StmtError::BadField("fields"));
    }
    if !(m["v"].is_i64() && m["v"].as_i64() == Some(1)) {
        return Err(StmtError::BadField("v"));
    }
    if m["type"].as_str() != Some(typ) {
        return Err(StmtError::BadField("type"));
    }
    let created = m["created_ms"].as_i64();
    if !m["created_ms"].is_i64()
        || !created.is_some_and(|n| (0..=msgsig::MAX_SAFE_INT).contains(&n))
    {
        return Err(StmtError::BadField("created_ms"));
    }
    for (k, v) in &m {
        let ok = match k.as_str() {
            "v" | "created_ms" => true,
            // ORCH-3386: the number of a link statement
            "ver" => {
                v.is_i64()
                    && v.as_i64()
                        .is_some_and(|n| (1..=msgsig::MAX_SAFE_INT).contains(&n))
            }
            _ => v.is_string(),
        };
        if !ok {
            return Err(StmtError::BadField("fields"));
        }
    }
    if sig.len() != 64 || !msgsig::verify_raw(key, &relaycard::signature_input(purpose, bytes), sig)
    {
        return Err(StmtError::BadSignature);
    }
    Ok(m)
}

// ------------------------------------------------------------------ the invite text

/// The parts of an invite text `orch-partner:1:<origin>:<relay_id>:<code>:<invite_id>:<secret>`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InviteText {
    pub origin: String,
    pub relay_id: String,
    /// The code without spaces (32 Crockford characters).
    pub fingerprint: String,
    pub invite_id: String,
    pub secret: String,
}

pub fn invite_text(
    origin: &str,
    relay_id: &str,
    fingerprint: &str,
    id: &str,
    secret: &str,
) -> String {
    format!(
        "{INVITE_PREFIX}{origin}:{relay_id}:{}:{id}:{secret}",
        fingerprint.replace(' ', "")
    )
}

/// Read an invite text (spaces and line breaks around it are dropped). `None` = not an invite text.
pub fn parse_invite(text: &str) -> Option<InviteText> {
    let t: String = text.split_whitespace().collect();
    let rest = t.strip_prefix(INVITE_PREFIX)?;
    let mut parts = rest.rsplitn(5, ':');
    let secret = parts.next()?.to_string();
    let invite_id = parts.next()?.to_string();
    let fingerprint = parts.next()?.to_string();
    let relay_id = parts.next()?.to_string();
    let origin = parts.next()?;
    let ok_fp = fingerprint.len() == 32
        && fingerprint
            .bytes()
            .all(|c| c.is_ascii_digit() || c.is_ascii_uppercase());
    let ok_secret = msgsig::b64url_decode_strict(&secret).is_some_and(|b| b.len() == 32);
    if !(valid_id(&relay_id, "rl_", 10) && valid_id(&invite_id, "pi_", 10) && ok_fp && ok_secret) {
        return None;
    }
    let origin = relaycard::normalize_origin(origin).filter(|o| o == origin)?;
    Some(InviteText {
        origin,
        relay_id,
        fingerprint,
        invite_id,
        secret,
    })
}

// ------------------------------------------------------------------ database

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS partners(id TEXT PRIMARY KEY, conn_id TEXT NOT NULL, relay_id TEXT NOT NULL,
            sign_key BLOB NOT NULL, card BLOB NOT NULL, role TEXT NOT NULL, invite_id TEXT NOT NULL,
            our_card_sha TEXT NOT NULL, their_card_sha TEXT NOT NULL, state TEXT NOT NULL,
            ours_ok INTEGER NOT NULL DEFAULT 0, theirs_ok INTEGER NOT NULL DEFAULT 0,
            paused_us INTEGER NOT NULL DEFAULT 0, paused_them INTEGER NOT NULL DEFAULT 0,
            them_note_ms INTEGER NOT NULL DEFAULT 0, us_note_ms INTEGER NOT NULL DEFAULT 0, label TEXT, created_at INTEGER NOT NULL, accepted_at INTEGER,
            ended_at INTEGER, end_why TEXT, last_ok_at INTEGER, last_fail TEXT);
         CREATE UNIQUE INDEX IF NOT EXISTS partners_live ON partners(relay_id) WHERE state!='removed';
         CREATE UNIQUE INDEX IF NOT EXISTS partners_live_key ON partners(sign_key) WHERE state!='removed';
         CREATE TABLE IF NOT EXISTS partner_invites(id TEXT PRIMARY KEY, label TEXT, code_hash TEXT NOT NULL,
            created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, used_at INTEGER, cancelled_at INTEGER,
            tries INTEGER NOT NULL DEFAULT 0);
         CREATE TABLE IF NOT EXISTS blocked_keys(key TEXT PRIMARY KEY, relay_id TEXT NOT NULL,
            fingerprint TEXT NOT NULL, name TEXT, blocked_at INTEGER NOT NULL, reason TEXT);
         CREATE TABLE IF NOT EXISTS fed_log(seq INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL,
            partner TEXT, link TEXT, dir TEXT NOT NULL, from_addr TEXT, to_addr TEXT, type TEXT NOT NULL,
            size INTEGER, result TEXT NOT NULL, why TEXT);
         CREATE INDEX IF NOT EXISTS fed_log_partner ON fed_log(partner, seq);
         CREATE INDEX IF NOT EXISTS fed_log_dir ON fed_log(dir, seq);
         CREATE INDEX IF NOT EXISTS fed_log_at ON fed_log(at);",
    )?;
    // ORCH-3728: a Remove note their relay did not get yet (sent again by `retry_notes`)
    crate::store::add_column(c, "partners", "pending_note TEXT")?;
    // ORCH-5026: the same for pause and resume (due since `note_due_at`) and for our accept (due since `accept_due_at`)
    crate::store::add_column(c, "partners", "note_due_at INTEGER")?;
    crate::store::add_column(c, "partners", "accept_due_at INTEGER")?;
    Ok(())
}

/// One audit line: who did what, never content.
pub fn log(c: &Connection, partner: Option<&str>, dir: &str, typ: &str, result: &str, why: &str) {
    let _ = c.execute(
        "INSERT INTO fed_log(at, partner, dir, type, result, why) VALUES(?1,?2,?3,?4,?5,?6)",
        params![
            now(),
            partner,
            dir,
            typ,
            result,
            (!why.is_empty()).then_some(why)
        ],
    );
}

/// A refusal before the signature is checked can come from anyone who knows a partner's public relay id, so it
/// writes at most one line a minute per partner; the next line says how many were left out in between.
pub const UNSIGNED_LOG_EVERY: i64 = 60;

pub(crate) fn log_unsigned(c: &Connection, partner: &str, typ: &str, why: &str) {
    static LAST: std::sync::OnceLock<
        std::sync::Mutex<std::collections::HashMap<String, (i64, u64)>>,
    > = std::sync::OnceLock::new();
    let t = now();
    let skipped = {
        // Only ids of partner rows reach this (never a stranger's claim), so the map stays as small as that list.
        let mut m = LAST
            .get_or_init(Default::default)
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let e = m.entry(partner.to_string()).or_insert((0, 0));
        // A clock that stepped back writes again at once rather than staying silent until it catches up.
        if (0..UNSIGNED_LOG_EVERY).contains(&(t - e.0)) {
            e.1 += 1;
            return;
        }
        e.0 = t;
        std::mem::take(&mut e.1)
    };
    let why = if skipped > 0 {
        format!("{why} (and {skipped} more not written)")
    } else {
        why.to_string()
    };
    log(c, Some(partner), "in", typ, "refused", &why);
}

/// The most lines from outside (`in`) the partner log keeps; the oldest go first (on top of the 90 days).
pub const FED_LOG_MAX_ROWS: i64 = 100_000;

fn key_hash(k: &[u8]) -> String {
    sha256_hex(k)
}

/// When a key was blocked, if it was.
pub fn blocked_at(c: &Connection, key: &[u8]) -> rusqlite::Result<Option<i64>> {
    c.query_row(
        "SELECT blocked_at FROM blocked_keys WHERE key=?1",
        [key_hash(key)],
        |r| r.get(0),
    )
    .optional()
}

/// Drop what ran out: waiting partners after 24 h become `removed` ("Not accepted"); log lines after 90 days.
/// The `/fed/v1` gate calls the log clean at most once a minute (FED_SWEEP_EVERY); the idle job and admin routes call this.
pub fn sweep(c: &Connection) -> rusqlite::Result<()> {
    clean_log(c)?;
    expire_waiting(c)?;
    crate::fedlinks::sweep(c)?;
    crate::fed::sweep(c)
}

/// Log lines older than 90 days, and past the row cap the oldest lines from outside.
fn clean_log(c: &Connection) -> rusqlite::Result<()> {
    c.execute("DELETE FROM fed_log WHERE at < ?1", [now() - 90 * 86400])?;
    // Only lines from outside (`in`) count against the cap, so they never push out what admins did or what we sent;
    // the cheap test on the key comes first, the walk only when the log is past the cap.
    let (lo, hi): (Option<i64>, Option<i64>) =
        c.query_row("SELECT MIN(seq), MAX(seq) FROM fed_log", [], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })?;
    if let (Some(lo), Some(hi)) = (lo, hi) {
        if hi - lo >= FED_LOG_MAX_ROWS {
            c.execute(
                "DELETE FROM fed_log WHERE dir='in' AND seq <= (SELECT seq FROM fed_log WHERE dir='in'
                 ORDER BY seq DESC LIMIT 1 OFFSET ?1)",
                [FED_LOG_MAX_ROWS],
            )?;
        }
    }
    Ok(())
}

/// Waiting partners after 24 h become `removed` ("Not accepted"). Cheap (a few partner rows), so it runs on every
/// `/fed/v1/*` call under the cap: an expired partner never gets a minute more.
fn expire_waiting(c: &Connection) -> rusqlite::Result<()> {
    let t = now();
    let gone: Vec<String> = c
        .prepare("SELECT id FROM partners WHERE state='waiting' AND created_at < ?1")?
        .query_map([t - WAITING_TTL], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    for id in gone {
        c.execute(
            "UPDATE partners SET state='removed', ended_at=?2, end_why='expired' WHERE id=?1",
            params![id, t],
        )?;
        log(
            c,
            Some(&id),
            "local",
            "expire",
            "ok",
            "not accepted within 24 hours",
        );
    }
    Ok(())
}

/// Is any `/fed/v1/*` route open: an invite that can still be used, or a partner that is not removed.
fn fed_open(c: &Connection) -> rusqlite::Result<bool> {
    let t = now();
    c.query_row(
        "SELECT EXISTS(SELECT 1 FROM partner_invites WHERE used_at IS NULL AND cancelled_at IS NULL
            AND expires_at > ?1 AND tries < ?2)
         OR EXISTS(SELECT 1 FROM partners WHERE state!='removed')",
        params![t, INVITE_TRIES],
        |r| r.get(0),
    )
}

pub(crate) fn own_relay_id(c: &Connection) -> rusqlite::Result<String> {
    c.query_row("SELECT v FROM meta WHERE k='relay_id'", [], |r| r.get(0))
}

pub struct Row {
    pub id: String,
    pub conn_id: String,
    pub relay_id: String,
    pub sign_key: [u8; 32],
    pub card: Option<Card>,
    pub role: String,
    pub invite_id: String,
    pub our_card_sha: String,
    pub their_card_sha: String,
    pub state: String,
    pub ours_ok: bool,
    pub theirs_ok: bool,
    pub paused_us: bool,
    pub paused_them: bool,
    pub them_note_ms: i64,
    pub us_note_ms: i64,
    pub label: Option<String>,
    pub created_at: i64,
    pub accepted_at: Option<i64>,
    pub ended_at: Option<i64>,
    pub end_why: Option<String>,
    pub last_ok_at: Option<i64>,
    pub last_fail: Option<String>,
}

const COLS: &str = "id, conn_id, relay_id, sign_key, card, role, invite_id, our_card_sha, their_card_sha, state,
    ours_ok, theirs_ok, paused_us, paused_them, them_note_ms, label, created_at, accepted_at, ended_at, end_why,
    last_ok_at, last_fail, us_note_ms";

fn card_aad(id: &str) -> String {
    format!("partners|{id}")
}

/// Their stored card: sealed at rest (partner-written), read again with the full card check.
fn open_card(master: &crypto::Key, id: &str, sealed: &[u8]) -> Option<Card> {
    let body = crypto::open(master, &card_aad(id), sealed)?;
    relaycard::verify_card(
        &body,
        &Expect {
            allow_loopback_http: test_loopback(),
            ..Default::default()
        },
    )
    .ok()
}

fn row(master: &crypto::Key) -> impl Fn(&rusqlite::Row) -> rusqlite::Result<Row> + '_ {
    move |r| {
        let id: String = r.get(0)?;
        let key: Vec<u8> = r.get(3)?;
        let sealed: Vec<u8> = r.get(4)?;
        Ok(Row {
            card: open_card(master, &id, &sealed),
            id,
            conn_id: r.get(1)?,
            relay_id: r.get(2)?,
            sign_key: <[u8; 32]>::try_from(key).map_err(|_| {
                rusqlite::Error::InvalidColumnType(
                    3,
                    "sign_key".into(),
                    rusqlite::types::Type::Blob,
                )
            })?,
            role: r.get(5)?,
            invite_id: r.get(6)?,
            our_card_sha: r.get(7)?,
            their_card_sha: r.get(8)?,
            state: r.get(9)?,
            ours_ok: r.get::<_, i64>(10)? != 0,
            theirs_ok: r.get::<_, i64>(11)? != 0,
            paused_us: r.get::<_, i64>(12)? != 0,
            paused_them: r.get::<_, i64>(13)? != 0,
            them_note_ms: r.get(14)?,
            label: r.get(15)?,
            created_at: r.get(16)?,
            accepted_at: r.get(17)?,
            ended_at: r.get(18)?,
            end_why: r.get(19)?,
            last_ok_at: r.get(20)?,
            last_fail: r.get(21)?,
            us_note_ms: r.get(22)?,
        })
    }
}

pub fn get_row(c: &Connection, master: &crypto::Key, id: &str) -> rusqlite::Result<Option<Row>> {
    c.query_row(
        &format!("SELECT {COLS} FROM partners WHERE id=?1"),
        [id],
        row(master),
    )
    .optional()
}

/// The partner that is not removed with this relay id.
pub fn live_by_relay(
    c: &Connection,
    master: &crypto::Key,
    relay_id: &str,
) -> rusqlite::Result<Option<Row>> {
    c.query_row(
        &format!("SELECT {COLS} FROM partners WHERE relay_id=?1 AND state!='removed'"),
        [relay_id],
        row(master),
    )
    .optional()
}

/// Is there a partner that is not removed with this signing key.
pub fn live_by_key(c: &Connection, key: &[u8]) -> rusqlite::Result<bool> {
    c.query_row(
        "SELECT EXISTS(SELECT 1 FROM partners WHERE sign_key=?1 AND state!='removed')",
        [key],
        |r| r.get(0),
    )
}

/// What the admin sees: one word for the partner's state.
pub fn shown(r: &Row) -> &'static str {
    match r.state.as_str() {
        "waiting" if !r.ours_ok => "needs_you",
        "waiting" => "waiting_them",
        "active" if r.paused_us => "paused_us",
        "active" if r.paused_them => "paused_them",
        "active" => "connected",
        _ if r.end_why.as_deref() == Some("blocked") => "blocked",
        _ => "removed",
    }
}

fn opt_time(t: Option<i64>) -> Value {
    t.map(|t| Value::String(fmt_time(t))).unwrap_or(Value::Null)
}

pub fn row_json(r: &Row, our_code: &str) -> Value {
    let (name, origin) = r
        .card
        .as_ref()
        .map(|c| (c.name.clone(), c.origin.clone()))
        .unwrap_or_default();
    json!({
        "id": r.id,
        "name": name,
        "origin": origin,
        "relay_id": r.relay_id,
        "label": r.label,
        "role": if r.role == "inviter" { "invited_them" } else { "invited_us" },
        "state": r.state,
        "shown": shown(r),
        "their_code": msgsig::fingerprint(&r.sign_key),
        "our_code": our_code,
        "ours_ok": r.ours_ok,
        "theirs_ok": r.theirs_ok,
        "paused_us": r.paused_us,
        "paused_them": r.paused_them,
        "created_at": fmt_time(r.created_at),
        "accepted_at": opt_time(r.accepted_at),
        "ended_at": opt_time(r.ended_at),
        "end_why": r.end_why,
        "last_ok_at": opt_time(r.last_ok_at),
        "last_fail": r.last_fail,
    })
}

// ------------------------------------------------------------------ our own keys and card

pub(crate) struct Me {
    pub(crate) relay_id: String,
    pub(crate) sign: ed25519_dalek::SigningKey,
    pub(crate) sign_public: [u8; 32],
    /// ORCH-3385: partners seal items to it
    pub(crate) box_secret: zeroize::Zeroizing<[u8; 32]>,
    pub(crate) box_public: [u8; 32],
    /// The served card body `{"card","sig"}` and its signed bytes.
    card_body: String,
    card_bytes: Vec<u8>,
}

pub(crate) fn me(app: &AppState, c: &Connection) -> Res<Me> {
    let Some(relaycard::KeyState::Ready(k)) = relaycard::load(c, &app.key)? else {
        return Err(conflict(
            "This relay's keys are lost, so it cannot connect to partners. See Signatures > Your relay's code.",
        ));
    };
    let Some(card_body) = app.relay_card.lock().unwrap().clone() else {
        return Err(conflict(
            "This relay has no card: its public address (ORCH_RELAY_PUBLIC_ORIGIN) must be an https address.",
        ));
    };
    let card = relaycard::verify_card(
        card_body.as_bytes(),
        &Expect {
            allow_loopback_http: test_loopback(),
            ..Default::default()
        },
    )
    .map_err(|_| internal("own card unreadable"))?;
    if card.sign_key != k.sign_public {
        return Err(internal("own card does not match the keys"));
    }
    Ok(Me {
        relay_id: own_relay_id(c)?,
        sign: k.sign.clone(),
        sign_public: k.sign_public,
        box_secret: k.box_secret.clone(),
        box_public: k.box_public,
        card_body,
        card_bytes: card.bytes,
    })
}

pub(crate) fn sign(me: &Me, purpose: &str, bytes: &[u8]) -> String {
    b64(&me
        .sign
        .sign(&relaycard::signature_input(purpose, bytes))
        .to_bytes())
}

// ------------------------------------------------------------------ talking to the other relay

/// Is this an address we may call: public https (looked up on every call), or with the test switch on,
/// `http://127.0.0.1:<port>`.
pub(crate) fn reachable(origin: &str) -> Result<reqwest::Url, String> {
    let u = reqwest::Url::parse(origin).map_err(|_| "not an address".to_string())?;
    if test_loopback()
        && u.scheme() == "http"
        && u.host() == Some(url::Host::Ipv4(std::net::Ipv4Addr::LOCALHOST))
        && u.port().is_some()
    {
        return Ok(u);
    }
    crate::subs_push::check_url(origin)
        .map_err(|_| "their address must be a public https address".to_string())
}

pub(crate) async fn client_for(u: &reqwest::Url) -> Result<reqwest::Client, String> {
    let local = u.scheme() == "http";
    let mut b = reqwest::Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .no_proxy()
        .https_only(!local)
        .connect_timeout(std::time::Duration::from_secs(5))
        .timeout(TIMEOUT);
    if let Some(url::Host::Domain(host)) = u.host() {
        let addrs =
            crate::subs_push::resolve_public(host, u.port_or_known_default().unwrap_or(443))
                .await?;
        b = b.resolve_to_addrs(host, &addrs);
    }
    b.build()
        .map_err(|_| "could not start the request".to_string())
}

pub(crate) async fn read_capped(mut r: reqwest::Response, cap: usize) -> Result<Vec<u8>, String> {
    let mut out = Vec::new();
    while let Some(chunk) = r
        .chunk()
        .await
        .map_err(|_| "the answer broke off".to_string())?
    {
        out.extend_from_slice(&chunk);
        if out.len() > cap {
            return Err("the answer is too big".into());
        }
    }
    Ok(out)
}

/// GET the served card at `origin` (at most 8 KB).
async fn fetch_served(origin: &str) -> Result<Vec<u8>, String> {
    let u = reachable(&format!("{origin}{}", relaycard::CARD_PATH))?;
    let client = client_for(&u).await?;
    let r = client
        .get(u)
        .header("user-agent", "orch-relay")
        .send()
        .await
        .map_err(|_| "no answer".to_string())?;
    if !r.status().is_success() {
        return Err(format!("it answered {}", r.status().as_u16()));
    }
    read_capped(r, 2 * relaycard::MAX_CARD_BYTES).await
}

/// Fetch and check the card at `origin` against what the invite says.
async fn fetch_card(inv: &InviteText) -> Result<(Card, Vec<u8>), ApiError> {
    let body = fetch_served(&inv.origin).await.map_err(|why| ApiError {
        status: StatusCode::BAD_GATEWAY,
        code: "not_reachable",
        message: format!(
            "Their relay could not be reached ({why}). Check the invite text and try again."
        ),
    })?;
    relaycard::verify_card(
        &body,
        &Expect {
            origin: Some(&inv.origin),
            fingerprint: Some(&inv.fingerprint),
            relay_id: Some(&inv.relay_id),
            allow_loopback_http: test_loopback(),
        },
    )
    .map(|card| (card, body))
    .map_err(|e| ApiError {
        status: StatusCode::UNPROCESSABLE_ENTITY,
        code: "card_mismatch",
        message: format!(
            "This invite does not match the relay at that address ({}). Ask their admin for a new invite.",
            e.code()
        ),
    })
}

/// POST a statement to the other relay. `Ok((status, answer))` when it answered at all.
pub(crate) async fn post_to(
    origin: &str,
    path: &str,
    body: &Value,
) -> Result<(u16, Value), String> {
    // ORCH-3988: a refusal before anything went out is marked, so a caller knows it changed nothing there
    let not_sent = |e: String| format!("{NOT_SENT} ({e})");
    let u = reachable(&format!("{origin}{path}")).map_err(not_sent)?;
    let client = client_for(&u).await.map_err(not_sent)?;
    let r = client
        .post(u)
        .header("user-agent", "orch-relay")
        .header(header::CONTENT_TYPE, "application/json")
        .body(body.to_string())
        .send()
        .await
        .map_err(|e| {
            if e.is_connect() {
                NO_CONNECT.to_string()
            } else if e.is_timeout() {
                "no answer within 10 s".to_string()
            } else {
                "the connection broke off".to_string()
            }
        })?;
    let s = r.status().as_u16();
    let b = read_capped(r, MAX_ANSWER).await?;
    Ok((s, serde_json::from_slice(&b).unwrap_or(Value::Null)))
}

/// `post_to`'s error when the call never reached their relay (so it surely changed nothing there).
pub(crate) const NO_CONNECT: &str = "could not connect";
/// `post_to`'s error start when the call was never sent (address refused, name not found, client not built).
const NOT_SENT: &str = "not sent";

/// Did `post_to` fail before anything reached their relay (ORCH-3988)?
fn never_sent(e: &str) -> bool {
    e == NO_CONNECT || e.starts_with(NOT_SENT)
}

/// A note or accept their relay did not get is sent again (`retry_notes`) for this long after the admin's click.
pub const NOTE_RETRY_TTL: i64 = 7 * 86400;

/// One signed note (or accept) ready to send.
struct Note {
    origin: String,
    path: &'static str,
    typ: &'static str,
    body: Value,
    /// The time in a state note (`us_note_ms`), 0 for an accept.
    ms: i64,
}

/// The accept (`accept` true) or the state note this partner still has to get, if one is due, with a new time.
fn due_note(app: &AppState, id: &str, accept: bool) -> Res<Option<Note>> {
    let c = app.db.lock().unwrap();
    let since = now() - NOTE_RETRY_TTL;
    let typ = if accept {
        c.query_row(
            "SELECT 'accept' FROM partners WHERE id=?1 AND state!='removed' AND accept_due_at>?2",
            params![id, since],
            |r| r.get::<_, String>(0),
        )
    } else {
        c.query_row(
            "SELECT pending_note FROM partners WHERE id=?1 AND ((state='removed' AND pending_note='removed'
                AND ended_at>?2) OR (state='active' AND pending_note IN ('paused','resumed') AND note_due_at>?2))",
            params![id, since],
            |r| r.get(0),
        )
    }
    .optional()?;
    let Some(typ) = typ else { return Ok(None) };
    let me = me(app, &c)?;
    let Some(r) = get_row(&c, &app.key, id)? else {
        return Ok(None);
    };
    let Some(origin) = r.card.as_ref().map(|c| c.origin.clone()) else {
        return Ok(None);
    };
    if accept {
        return Ok(Some(Note {
            origin,
            path: "/fed/v1/accept",
            typ: "accept",
            body: accept_body(&me, &r),
            ms: 0,
        }));
    }
    let typ = NOTE_STATES
        .into_iter()
        .find(|s| *s == typ)
        .ok_or_else(|| internal("note state"))?;
    let ms = now_ms().max(r.us_note_ms + 1);
    c.execute(
        "UPDATE partners SET us_note_ms=?2 WHERE id=?1",
        params![id, ms],
    )?;
    Ok(Some(Note {
        origin,
        path: "/fed/v1/state",
        typ,
        body: state_body(&me, &r, typ, ms),
        ms,
    }))
}

/// ORCH-3728, ORCH-5026: send every accept, pause, resume and Remove note their relay has not got yet again (called
/// by the idle sweep), so a relay that was down for a moment still learns it and both sides agree. The accept goes
/// first: their relay takes a pause only from a connected partner.
pub async fn retry_notes(app: &AppState) {
    let ids: Vec<String> = {
        let c = app.db.lock().unwrap();
        match c
            .prepare("SELECT id FROM partners WHERE pending_note IS NOT NULL OR accept_due_at IS NOT NULL")
            .and_then(|mut st| st.query_map([], |r| r.get(0))?.collect::<Result<_, _>>())
        {
            Ok(v) => v,
            Err(e) => {
                tracing::warn!("partner notes: {e}");
                return;
            }
        }
    };
    for id in ids {
        for accept in [true, false] {
            match due_note(app, &id, accept) {
                Ok(Some(n)) => {
                    // An accept they did not get: a state note would not arrive either, the next sweep sends both.
                    if !deliver(app, &id, n).await && accept {
                        break;
                    }
                }
                Ok(None) => {}
                Err(e) => tracing::warn!("partner notes: {}", e.message),
            }
        }
    }
}

/// Partners' cards are read again this often (seconds).
pub const CARDS_EVERY: i64 = 86400;

/// #6101: once a day (called by the idle sweep) read every connected partner's card at its address again, so a new
/// name of theirs shows here. Only a card with the pinned keys, relay id and address and a higher `seq` replaces
/// the stored one (contract section 3); anything else changes nothing and the next day looks again.
pub async fn refresh_cards(app: &AppState, at: i64) {
    let rows: Vec<Row> = {
        let c = app.db.lock().unwrap();
        let last = c
            .query_row("SELECT v FROM meta WHERE k='partner_cards_at'", [], |r| {
                r.get::<_, String>(0)
            })
            .optional()
            .ok()
            .flatten()
            .and_then(|v| v.parse::<i64>().ok());
        // a clock that stepped back looks again at once
        if last.is_some_and(|l| (0..CARDS_EVERY).contains(&(at - l))) {
            return;
        }
        let read = c
            .execute(
                "INSERT INTO meta(k,v) VALUES('partner_cards_at',?1) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                [at.to_string()],
            )
            .and_then(|_| {
                c.prepare(&format!("SELECT {COLS} FROM partners WHERE state='active'"))?
                    .query_map([], row(&app.key))?
                    .collect::<rusqlite::Result<_>>()
            });
        match read {
            Ok(v) => v,
            Err(e) => {
                tracing::warn!("partner cards: {e}");
                return;
            }
        }
    };
    for r in rows {
        let Some(have) = r.card else { continue };
        let Ok(body) = fetch_served(&have.origin).await else {
            continue;
        };
        let Ok(new) = relaycard::verify_card(
            &body,
            &Expect {
                origin: Some(&have.origin),
                relay_id: Some(&r.relay_id),
                allow_loopback_http: test_loopback(),
                ..Default::default()
            },
        ) else {
            continue;
        };
        if new.sign_key != r.sign_key || new.box_key != have.box_key || new.seq <= have.seq {
            continue;
        }
        let sealed = crypto::seal(&app.key, &card_aad(&r.id), &body);
        let c = app.db.lock().unwrap();
        // the row may have ended or been replaced while we asked
        if let Err(e) = c.execute(
            "UPDATE partners SET card=?2 WHERE id=?1 AND state='active' AND sign_key=?3",
            params![r.id, sealed, r.sign_key.to_vec()],
        ) {
            tracing::warn!("partner cards: {e}");
        }
    }
}

/// Send a signed state note (or accept) and record how it went on the partner row.
async fn deliver(app: &AppState, id: &str, n: Note) -> bool {
    let typ = n.typ;
    let res = post_to(&n.origin, n.path, &n.body).await;
    let c = app.db.lock().unwrap();
    let (ok, why) = match &res {
        Ok((200, _)) => (true, String::new()),
        // their gate is closed to us: they hold no live partner row for this relay any more
        Ok((404, _)) => (
            false,
            "their relay no longer has you as a partner (404)".to_string(),
        ),
        Ok((s, v)) => (
            false,
            format!("their relay refused it ({s} {})", peer_code(v)),
        ),
        Err(e) => (false, e.clone()),
    };
    // It is due from the admin's click and stays due until their relay answered it for good (taken, or they hold no
    // such partner). Not sent, busy, down and a clock refusal are sent again (ORCH-3988: a 401 "clock" is not
    // final), and so is a pause that came before our accept (409 "wrong_state").
    let again = match &res {
        Err(_) => true,
        Ok((s, v)) => {
            matches!(*s, 408 | 429)
                || *s >= 500
                || (*s == 401 && peer_code(v) == "clock")
                || (*s == 409 && peer_code(v) == "wrong_state")
        }
    };
    if !again {
        let _ = if typ == "accept" {
            c.execute("UPDATE partners SET accept_due_at=NULL WHERE id=?1", [id])
        } else {
            // Only the newest note settles it: a click during this send has its own note, still due.
            c.execute(
                "UPDATE partners SET pending_note=NULL, note_due_at=NULL WHERE id=?1 AND us_note_ms=?2",
                params![id, n.ms],
            )
        };
    }
    if ok {
        let _ = c.execute(
            "UPDATE partners SET last_ok_at=?2, last_fail=NULL WHERE id=?1",
            params![id, now()],
        );
    } else {
        let _ = c.execute(
            "UPDATE partners SET last_fail=?2 WHERE id=?1",
            params![id, why],
        );
    }
    log(
        &c,
        Some(id),
        "out",
        typ,
        if ok { "ok" } else { "failed" },
        &why,
    );
    ok
}

// ------------------------------------------------------------------ public routes (/fed/v1/*)

/// Only a short protocol code of the other relay is kept, never its free text (a rogue partner could write anything).
pub(crate) fn peer_code(v: &Value) -> &str {
    let c = v["error"].as_str().or(v["code"].as_str()).unwrap_or("");
    if !c.is_empty() && c.len() <= 40 && c.bytes().all(|b| b.is_ascii_lowercase() || b == b'_') {
        c
    } else {
        "refused"
    }
}

/// Unsigned calls (hellos with an invite code) of all senders together, per minute. Statements signed by a
/// partner (accept, state) never count here, so a flood of hellos cannot lock real partners out (ORCH-3987).
pub const FED_CALLS_PER_MINUTE: u32 = 600;
/// All `/fed/v1/*` calls of one source address, per minute (checked first, before any database work).
pub const FED_CALLS_PER_SOURCE_MINUTE: u32 = 60;
/// Refused calls (401/403: wrong signature, unknown partner, wrong code) of one source address, per minute; past it that
/// address is refused for the rest of the minute.
pub const FED_REFUSED_PER_SOURCE_MINUTE: u32 = 10;

/// The per-minute counters of one cap: (the minute they were last cleared, counts by (relay, key)).
pub(crate) type Minutes =
    std::sync::Mutex<(i64, std::collections::HashMap<(String, String), (i64, u32)>)>;
/// Keys one cap counts in one minute (the map never grows past it). Past it, a new key of the minute is not counted
/// per address (ORCH-3987 review): a shared overflow count would let a flood from many addresses refuse a real
/// partner. Such a flood is still held: every hello counts against the shared cap (FED_CALLS_PER_MINUTE), and an
/// accept or state note needs a partner's signature (a wrong one writes at most one log line per partner a minute).
const WINDOW_KEYS_MAX: usize = 10_000;

/// Count `add` more in this minute's window of `key` (per relay: two test relays in one process do not share it);
/// with `add` 0 only read (nothing is stored). True while the count is within `limit`.
pub(crate) fn window(
    w: &'static std::sync::OnceLock<Minutes>,
    relay: &str,
    key: &str,
    add: u32,
    limit: u32,
) -> bool {
    let mut g = w
        .get_or_init(Default::default)
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let minute = now() / 60;
    if g.0 != minute {
        g.1.clear(); // a new minute: every count starts again (cleared once a minute, never per call)
        g.0 = minute;
    }
    let k = (relay.to_string(), key.to_string());
    if !g.1.contains_key(&k) && g.1.len() >= WINDOW_KEYS_MAX {
        return true;
    }
    if add == 0 {
        return g.1.get(&k).is_none_or(|e| e.1 <= limit);
    }
    let e = g.1.entry(k).or_insert((minute, 0));
    e.1 = e.1.saturating_add(add);
    e.1 <= limit
}

static SHARED: std::sync::OnceLock<Minutes> = std::sync::OnceLock::new();
static SOURCE: std::sync::OnceLock<Minutes> = std::sync::OnceLock::new();
static SOURCE_REFUSED: std::sync::OnceLock<Minutes> = std::sync::OnceLock::new();

/// The `/fed/v1/*` calls clean the partner log at most this often (seconds); the admin pages still clean it on
/// every load. A clean that failed is tried again on the next call.
pub const FED_SWEEP_EVERY: i64 = 60;

/// Per relay (keyed by its public address): when the gate last cleaned the log, and whether the last look at the
/// database found the routes open. A call over a cap is answered from this alone, with no database work.
#[derive(Default)]
struct GateMemo {
    swept_at: Option<i64>,
    open: bool,
}

fn gate_memo<T>(relay: &str, f: impl FnOnce(&mut GateMemo) -> T) -> T {
    static MEMO: std::sync::OnceLock<
        std::sync::Mutex<std::collections::HashMap<String, GateMemo>>,
    > = std::sync::OnceLock::new();
    let mut m = MEMO
        .get_or_init(Default::default)
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    f(m.entry(relay.to_string()).or_default())
}

/// Is a sweep due for this relay; if so it counts as done now. A clock that stepped back sweeps again at once.
fn fed_sweep_due(relay: &str, t: i64) -> bool {
    gate_memo(relay, |g| {
        let due = g
            .swept_at
            .is_none_or(|at| !(0..FED_SWEEP_EVERY).contains(&(t - at)));
        if due {
            g.swept_at = Some(t);
        }
        due
    })
}

/// In front of every `/fed/v1/*` route, before the body is read and before the method is checked. The caps come
/// first and need no database: per source address (all calls, and refused ones), then the shared one for unsigned
/// hellos only. Over a cap, a relay whose routes were open at the last look answers 429, a closed one answers
/// exactly like a route that does not exist. Under them: the log is cleaned at most once a minute, waiting
/// partners past 24 h expire, then closed (no open invite, no partner) answers like a route that does not exist.
async fn fed_gate(
    State(app): State<AppState>,
    req: axum::extract::Request,
    next: axum::middleware::Next,
) -> axum::response::Response {
    let relay = app.cfg.public_url.as_str();
    let peer = req
        .extensions()
        .get::<axum::extract::ConnectInfo<std::net::SocketAddr>>()
        .map(|c| c.0);
    let source = addr_group(&crate::signin_pages::client_addr(peer, req.headers()));
    let over = !window(
        &SOURCE_REFUSED,
        relay,
        &source,
        0,
        FED_REFUSED_PER_SOURCE_MINUTE,
    ) || !window(&SOURCE, relay, &source, 1, FED_CALLS_PER_SOURCE_MINUTE)
        || (req.uri().path() == "/fed/v1/hello"
            && !window(&SHARED, relay, "", 1, FED_CALLS_PER_MINUTE));
    if over {
        if gate_memo(relay, |g| g.open) {
            return rate_limited().into_response();
        }
        return crate::api::not_found_page(req.uri().clone()).await;
    }
    let open = {
        let c = app.db.lock().unwrap();
        if fed_sweep_due(relay, now()) && clean_log(&c).is_err() {
            gate_memo(relay, |g| g.swept_at = None);
        }
        let open = expire_waiting(&c).is_ok() && fed_open(&c).unwrap_or(false);
        gate_memo(relay, |g| g.open = open);
        open
    };
    if !open {
        return crate::api::not_found_page(req.uri().clone()).await;
    }
    let r = next.run(req).await;
    // Refused as not verified (unknown partner, wrong signature or code, off clock); a partner's own late or
    // doubled note (409, 422) does not count.
    if matches!(r.status(), StatusCode::UNAUTHORIZED | StatusCode::FORBIDDEN) {
        window(
            &SOURCE_REFUSED,
            relay,
            &source,
            1,
            FED_REFUSED_PER_SOURCE_MINUTE,
        );
    }
    r
}

pub fn router(app: AppState) -> Router<AppState> {
    Router::new()
        .route("/fed/v1/hello", post(hello))
        .route("/fed/v1/accept", post(accept))
        .route("/fed/v1/state", post(state_note))
        .route(crate::fedlinks::LINK_PATH, post(crate::fedlinks::link_note))
        .layer(DefaultBodyLimit::max(MAX_FED_BODY))
        // ORCH-3385: deliver has its own body cap (1 MiB); the same gate stands in front of it
        .merge(crate::fed::router())
        .layer(axum::middleware::from_fn_with_state(app, fed_gate))
}

pub(crate) fn refuse(status: StatusCode, code: &'static str, m: impl Into<String>) -> ApiError {
    ApiError {
        status,
        code,
        message: m.into(),
    }
}

fn field<'a>(m: &'a Map<String, Value>, k: &str) -> &'a str {
    m.get(k).and_then(Value::as_str).unwrap_or("")
}

fn clock_ok(created_ms: i64) -> bool {
    (created_ms - now_ms()).abs() <= CLOCK_SKEW_MS
}

fn clock_refusal() -> ApiError {
    refuse(
        StatusCode::UNAUTHORIZED,
        "clock",
        format!(
            "The clocks of the two relays differ by more than 5 minutes (our time: {} ms).",
            now_ms()
        ),
    )
}

/// The outer body `{"<name>": "<b64 signed bytes>", "sig": "<b64>"}` (+ the hello's extra fields).
fn outer(body: &[u8], fields: &[&str]) -> Res<Map<String, Value>> {
    let m = msgsig::read_strict_json(body).map_err(|_| {
        refuse(
            StatusCode::UNPROCESSABLE_ENTITY,
            "bad_json",
            "The body is not strict JSON.",
        )
    })?;
    if m.len() != fields.len()
        || fields
            .iter()
            .any(|f| !m.get(*f).is_some_and(Value::is_string))
    {
        return Err(refuse(
            StatusCode::UNPROCESSABLE_ENTITY,
            "bad_field",
            format!("The body must have exactly: {}.", fields.join(", ")),
        ));
    }
    Ok(m)
}

fn b64_field(m: &Map<String, Value>, k: &str) -> Res<Vec<u8>> {
    msgsig::b64url_decode_strict(field(m, k)).ok_or_else(|| {
        refuse(
            StatusCode::UNPROCESSABLE_ENTITY,
            "bad_field",
            format!("{k} is not base64url."),
        )
    })
}

/// code hash, expires, used, taken back, tries, label
type InviteRow = (String, i64, Option<i64>, Option<i64>, i64, Option<String>);

fn gone() -> ApiError {
    refuse(
        StatusCode::UNAUTHORIZED,
        "invite_gone",
        "This invite is not valid any more (used, taken back, run out or tried too often). Ask for a new one.",
    )
}

/// A refusal of a hello for an open invite: it costs the invite one of its five tries.
fn count_try(
    c: &Connection,
    invite_id: &str,
    code: &'static str,
    status: StatusCode,
    msg: &str,
    why: &str,
) -> ApiError {
    let _ = c.execute(
        "UPDATE partner_invites SET tries=tries+1 WHERE id=?1",
        [invite_id],
    );
    log(
        c,
        None,
        "in",
        "hello",
        "refused",
        &format!("invite {invite_id}: {why}"),
    );
    refuse(status, code, msg)
}

/// A hello that passed every check that needs no network.
struct HelloOk {
    invite_id: String,
    label: Option<String>,
    card: Card,
    served: String,
    hello_bytes: Vec<u8>,
    our_card_sha: String,
}

enum HelloStep {
    /// The same hello again after it was stored (its answer was lost): answer as before.
    Again,
    Check(Box<HelloOk>),
}

fn hello_check(app: &AppState, c: &Connection, body: &[u8]) -> Res<HelloStep> {
    let m = outer(
        body,
        &["invite_id", "secret", "card", "card_sig", "hello", "sig"],
    )?;
    let invite_id = field(&m, "invite_id").to_string();
    let inv: Option<InviteRow> = c
        .query_row(
            "SELECT code_hash, expires_at, used_at, cancelled_at, tries, label FROM partner_invites WHERE id=?1",
            [&invite_id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?)),
        )
        .optional()?;
    // An unknown invite is not logged: anyone can send one (no log rows for strangers).
    let Some((hash, expires, used, cancelled, tries, label)) = inv else {
        return Err(gone());
    };
    let secret_ok = ct_eq(&token_hash(field(&m, "secret")), &hash);
    if used.is_some() && secret_ok {
        let again = msgsig::b64url_decode_strict(field(&m, "hello")).map(|hb| sha_b64(&hb));
        let same: bool = c.query_row(
            "SELECT EXISTS(SELECT 1 FROM partners WHERE invite_id=?1 AND conn_id=?2 AND state!='removed')",
            params![invite_id, again.unwrap_or_default()],
            |r| r.get(0),
        )?;
        if same {
            return Ok(HelloStep::Again);
        }
    }
    if used.is_some() || cancelled.is_some() || expires <= now() || tries >= INVITE_TRIES {
        return Err(gone());
    }
    // From here every refusal costs the invite one of its five tries.
    let fail =
        |code, status, msg: &str, why: &str| count_try(c, &invite_id, code, status, msg, why);
    if !secret_ok {
        return Err(fail(
            "bad_code",
            StatusCode::UNAUTHORIZED,
            "The invite text is wrong. Copy it again from their admin.",
            "wrong secret",
        ));
    }
    let served = json!({"card": field(&m, "card"), "sig": field(&m, "card_sig")}).to_string();
    let card = match relaycard::verify_card(
        served.as_bytes(),
        &Expect {
            allow_loopback_http: test_loopback(),
            ..Default::default()
        },
    ) {
        Ok(card) => card,
        Err(e) => {
            return Err(fail(
                "bad_card",
                StatusCode::UNPROCESSABLE_ENTITY,
                "Your relay's card was refused.",
                &format!("card {}", e.code()),
            ))
        }
    };
    let me = me(app, c)?;
    if card.relay_id == me.relay_id || card.sign_key == me.sign_public {
        return Err(fail(
            "own_relay",
            StatusCode::UNPROCESSABLE_ENTITY,
            "This is the relay's own invite.",
            "own relay",
        ));
    }
    if let Some(at) = blocked_at(c, &card.sign_key)? {
        return Err(fail(
            "blocked",
            StatusCode::FORBIDDEN,
            &format!("This relay's code was blocked on {}.", fmt_time(at)),
            "blocked key",
        ));
    }
    let bad_hello = |why: &str| {
        fail(
            "bad_hello",
            StatusCode::UNAUTHORIZED,
            "The hello was refused.",
            why,
        )
    };
    let (Some(hello_bytes), Some(sig)) = (
        msgsig::b64url_decode_strict(field(&m, "hello")),
        msgsig::b64url_decode_strict(field(&m, "sig")),
    ) else {
        return Err(bad_hello("hello not base64url"));
    };
    let h = read_statement(
        &hello_bytes,
        &sig,
        &card.sign_key,
        "relay-hello",
        "relay-hello",
        &HELLO_FIELDS,
    )
    .map_err(|e| bad_hello(&format!("hello {}", e.code())))?;
    if field(&h, "invite_id") != invite_id
        || field(&h, "a_relay_id") != me.relay_id
        || field(&h, "a_sign_key") != b64(&me.sign_public)
        || field(&h, "b_card_sha256") != sha_b64(&card.bytes)
        || msgsig::b64url_decode_strict(field(&h, "nonce")).is_none_or(|n| n.len() != 16)
    {
        return Err(bad_hello("hello fields"));
    }
    if !clock_ok(h["created_ms"].as_i64().unwrap_or(0)) {
        let _ = fail("clock", StatusCode::UNAUTHORIZED, "", "clock");
        return Err(clock_refusal());
    }
    if live_by_key(c, &card.sign_key)? {
        return Err(fail(
            "already_partner",
            StatusCode::CONFLICT,
            "Your relay is already a partner of this relay (or waiting). Its admin must remove it first.",
            "already a partner",
        ));
    }
    // A relay id held here under another key is checked in `hello`, after B's card was fetched from its own
    // address, so the address logged on that partner is one B really serves.
    Ok(HelloStep::Check(Box::new(HelloOk {
        invite_id,
        label,
        card,
        served,
        hello_bytes,
        our_card_sha: sha_b64(&me.card_bytes),
    })))
}

/// A hello whose card names a relay id that a partner here (not removed) already has under another code
/// (ORCH-3769). The relay id is a random label, not bound to the key, so a relay holding an invite could claim
/// another relay's id: it is refused, and the line goes on the row that has the id, naming the address that
/// claimed it (checked: B serves that card there), so the admin sees it. A hello never replaces a row; only the admin pasting an invite does (see
/// `admin_accept_invite`, the admin's own choice), so a fake claim that came first cannot keep the real relay out.
fn relay_id_taken(
    c: &Connection,
    other: &Row,
    card: &Card,
    fail: impl Fn(&'static str, StatusCode, &str, &str) -> ApiError,
) -> ApiError {
    log(
        c,
        Some(&other.id),
        "in",
        "hello",
        "refused",
        &format!(
            "the relay at {} claims this relay id under another code",
            card.origin
        ),
    );
    fail(
        "relay_id_taken",
        StatusCode::CONFLICT,
        "This relay already has a partner with your relay id under another code. Send their admin an invite from your relay instead.",
        "relay id taken by another code",
    )
}

/// `POST /fed/v1/hello` `{"invite_id","secret","card","card_sig","hello","sig"}`: relay B answers our invite.
/// Its card must also be served at its own address with the same key and relay id. That binds only the address:
/// nobody can show another relay's address under their own key, but the name and the relay id are what B says.
/// The codes the two admins compare are what tells them apart; a relay id held here under another code is
/// refused (`relay_id_taken`).
async fn hello(State(app): State<AppState>, body: Bytes) -> Res<Json<Value>> {
    let ok = || Json(json!({"ok": true, "state": "waiting"}));
    let h = {
        let c = app.db.lock().unwrap();
        match hello_check(&app, &c, &body)? {
            HelloStep::Again => return Ok(ok()),
            HelloStep::Check(h) => h,
        }
    };
    let served_there = fetch_served(&h.card.origin).await.and_then(|b| {
        relaycard::verify_card(
            &b,
            &Expect {
                origin: Some(&h.card.origin),
                allow_loopback_http: test_loopback(),
                ..Default::default()
            },
        )
        .map_err(|e| e.code().to_string())
    });
    let c = app.db.lock().unwrap();
    match served_there {
        Ok(there) if there.sign_key == h.card.sign_key && there.relay_id == h.card.relay_id => {}
        Ok(_) => {
            return Err(count_try(
                &c,
                &h.invite_id,
                "bad_card",
                StatusCode::UNPROCESSABLE_ENTITY,
                "The card at your relay's address has another code or relay id.",
                "card at their address differs",
            ))
        }
        Err(e) => {
            return Err(count_try(
                &c,
                &h.invite_id,
                "bad_card",
                StatusCode::UNPROCESSABLE_ENTITY,
                "Your relay's card could not be fetched from its own address.",
                &format!("card at their address: {e}"),
            ))
        }
    }
    // Again under the lock: the invite still open, no partner with this relay or key meanwhile.
    if live_by_key(&c, &h.card.sign_key)? {
        return Err(refuse(
            StatusCode::CONFLICT,
            "already_partner",
            "Your relay is already a partner of this relay (or waiting).",
        ));
    }
    if let Some(other) = live_by_relay(&c, &app.key, &h.card.relay_id)? {
        return Err(relay_id_taken(
            &c,
            &other,
            &h.card,
            |code, status, msg, why| count_try(&c, &h.invite_id, code, status, msg, why),
        ));
    }
    let id = rand_id("pt_", 10);
    let tx = c.unchecked_transaction()?;
    let n = tx.execute(
        "UPDATE partner_invites SET used_at=?2 WHERE id=?1 AND used_at IS NULL AND cancelled_at IS NULL
            AND expires_at > ?2 AND tries < ?3",
        params![h.invite_id, now(), INVITE_TRIES],
    )?;
    if n != 1 {
        return Err(gone());
    }
    tx.execute(
        "INSERT INTO partners(id, conn_id, relay_id, sign_key, card, role, invite_id, our_card_sha, their_card_sha,
            state, label, created_at) VALUES(?1,?2,?3,?4,?5,'inviter',?6,?7,?8,'waiting',?9,?10)",
        params![
            id,
            sha_b64(&h.hello_bytes),
            h.card.relay_id,
            h.card.sign_key.to_vec(),
            crypto::seal(&app.key, &card_aad(&id), h.served.as_bytes()),
            h.invite_id,
            h.our_card_sha,
            sha_b64(&h.card.bytes),
            h.label,
            now()
        ],
    )?;
    log(
        &tx,
        Some(&id),
        "in",
        "hello",
        "ok",
        &format!("invite {}", h.invite_id),
    );
    tx.commit()?;
    Ok(ok())
}

/// The common checks of a statement from a partner (accept, state): body, the live partner it names, block list,
/// signature by its pinned key, addressed to us, its connection, its time.
pub(crate) fn partner_statement(
    app: &AppState,
    c: &Connection,
    body: &[u8],
    name: &str,
    typ: &str,
    fields: &[&str],
) -> Res<(Row, Map<String, Value>)> {
    let m = outer(body, &[name, "sig"])?;
    let bytes = b64_field(&m, name)?;
    let sig = b64_field(&m, "sig")?;
    // Find the partner by the relay id it claims; nothing else is used before the signature.
    let claimed = msgsig::read_strict_json(&bytes)
        .ok()
        .and_then(|x| {
            x.get("from_relay")
                .and_then(Value::as_str)
                .map(str::to_string)
        })
        .unwrap_or_default();
    // Unknown sender, blocked key, unreadable stored card or wrong signature: one and the same answer, so a
    // stranger cannot learn who our partners are or whom we blocked. Only known partners get a log line, and as
    // nothing is signed yet, at most one a minute (log_unsigned).
    let unknown = || {
        refuse(
            StatusCode::UNAUTHORIZED,
            "unknown_key",
            "The signature does not match a partner of this relay.",
        )
    };
    let Some(row) = live_by_relay(c, &app.key, &claimed)? else {
        return Err(unknown());
    };
    if row.card.is_none() {
        log_unsigned(c, &row.id, typ, "their stored card cannot be read");
        return Err(unknown());
    }
    if blocked_at(c, &row.sign_key)?.is_some() {
        log_unsigned(c, &row.id, typ, "blocked key");
        return Err(unknown());
    }
    let s = match read_statement(&bytes, &sig, &row.sign_key, typ, typ, fields) {
        Ok(s) => s,
        Err(e) => {
            let why = if e == StmtError::BadSignature {
                "signature does not match their code (new keys on their side?)".to_string()
            } else {
                e.code().to_string()
            };
            log_unsigned(c, &row.id, typ, &why);
            return Err(unknown());
        }
    };
    let own = own_relay_id(c)?;
    if field(&s, "to_relay") != own || field(&s, "conn_id") != row.conn_id {
        log(
            c,
            Some(&row.id),
            "in",
            typ,
            "refused",
            "not for this connection",
        );
        return Err(refuse(
            StatusCode::UNAUTHORIZED,
            "wrong_connection",
            "This is not for this relay or this connection.",
        ));
    }
    if !clock_ok(s["created_ms"].as_i64().unwrap_or(0)) {
        log(c, Some(&row.id), "in", typ, "refused", "clock");
        return Err(clock_refusal());
    }
    Ok((row, s))
}

/// `POST /fed/v1/accept` `{"accept","sig"}`: the other admin confirmed the codes.
async fn accept(State(app): State<AppState>, body: Bytes) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let (row, s) = partner_statement(&app, &c, &body, "accept", "relay-accept", &ACCEPT_FIELDS)?;
    let (a, b) = if row.role == "inviter" {
        (&row.our_card_sha, &row.their_card_sha)
    } else {
        (&row.their_card_sha, &row.our_card_sha)
    };
    if field(&s, "invite_id") != row.invite_id
        || field(&s, "a_card_sha256") != a
        || field(&s, "b_card_sha256") != b
    {
        log(
            &c,
            Some(&row.id),
            "in",
            "relay-accept",
            "refused",
            "cards or invite differ",
        );
        return Err(refuse(
            StatusCode::UNAUTHORIZED,
            "wrong_connection",
            "The accept names other cards or another invite.",
        ));
    }
    if row.state == "waiting" {
        let active = row.ours_ok;
        c.execute(
            "UPDATE partners SET theirs_ok=1, state=?2, accepted_at=?3, last_ok_at=?4 WHERE id=?1",
            params![
                row.id,
                if active { "active" } else { "waiting" },
                active.then_some(now()),
                now()
            ],
        )?;
    }
    log(&c, Some(&row.id), "in", "accept", "ok", "");
    let r = get_row(&c, &app.key, &row.id)?.ok_or_else(|| internal("row gone"))?;
    Ok(Json(json!({"ok": true, "state": r.state})))
}

/// `POST /fed/v1/state` `{"note","sig"}`: the other side paused, resumed or removed us.
async fn state_note(State(app): State<AppState>, body: Bytes) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let (row, s) = partner_statement(&app, &c, &body, "note", "relay-state", &STATE_FIELDS)?;
    let created = s["created_ms"].as_i64().unwrap_or(0);
    let st = field(&s, "state");
    if !NOTE_STATES.contains(&st) {
        log(&c, Some(&row.id), "in", "state", "refused", "unknown state");
        return Err(refuse(
            StatusCode::UNPROCESSABLE_ENTITY,
            "bad_field",
            "Unknown state.",
        ));
    }
    // Notes only move forward: an older or replayed note changes nothing.
    if created <= row.them_note_ms {
        log(
            &c,
            Some(&row.id),
            "in",
            "state",
            "refused",
            "older than the last note",
        );
        return Err(refuse(
            StatusCode::CONFLICT,
            "stale",
            "An older note than the last one.",
        ));
    }
    match (st, row.state.as_str()) {
        ("removed", _) => {
            let why = if row.state == "waiting" {
                "not_accepted"
            } else {
                "removed_by_them"
            };
            c.execute(
                "UPDATE partners SET state='removed', ended_at=?2, end_why=?3, them_note_ms=?4 WHERE id=?1",
                params![row.id, now(), why, created],
            )?;
        }
        ("paused", "active") | ("resumed", "active") => {
            c.execute(
                "UPDATE partners SET paused_them=?2, them_note_ms=?3, last_ok_at=?4 WHERE id=?1",
                params![row.id, (st == "paused") as i64, created, now()],
            )?;
        }
        _ => {
            log(
                &c,
                Some(&row.id),
                "in",
                "state",
                "refused",
                &format!("{st} while {}", row.state),
            );
            return Err(refuse(
                StatusCode::CONFLICT,
                "wrong_state",
                "Not possible in this state.",
            ));
        }
    }
    log(&c, Some(&row.id), "in", st, "ok", "");
    // ORCH-3386: our linked workspaces see it, and texts of a removed partner end
    if row.state == "active" {
        crate::fedlinks::hint(&app, &c, &row.id)?;
    }
    if st == "removed" {
        crate::fed::sweep(&c)?;
        crate::fed::tell_senders(&app, &c)?;
    }
    drop(c);
    if st == "resumed" {
        crate::fed::wake(&app, &row.id);
    }
    Ok(Json(json!({"ok": true})))
}

// ------------------------------------------------------------------ admin API

pub fn admin_router() -> Router<AppState> {
    Router::new()
        .route("/admin/api/partners", get(admin_list))
        .route("/admin/api/partners/invites", post(admin_invite))
        .route(
            "/admin/api/partners/invites/:id",
            axum::routing::delete(admin_cancel_invite),
        )
        .route("/admin/api/partners/accept", post(admin_accept_invite))
        .route("/admin/api/partners/log.csv", get(admin_log_csv))
        .route("/admin/api/partners/:id", get(admin_get))
        .route(
            "/admin/api/partners/:id/links",
            post(crate::fedlinks::admin_share),
        )
        .route(
            "/admin/api/partners/:id/links/:link",
            post(crate::fedlinks::admin_change),
        )
        .route("/admin/api/partners/:id/:action", post(admin_action))
}

fn our_code(app: &AppState, c: &Connection) -> String {
    match relaycard::load(c, &app.key) {
        Ok(Some(relaycard::KeyState::Ready(k))) => msgsig::fingerprint(&k.sign_public),
        _ => String::new(),
    }
}

fn invite_json(r: &rusqlite::Row) -> rusqlite::Result<Value> {
    let expires: i64 = r.get(3)?;
    let used: Option<i64> = r.get(4)?;
    let cancelled: Option<i64> = r.get(5)?;
    let tries: i64 = r.get(6)?;
    let state = if used.is_some() {
        "used"
    } else if cancelled.is_some() {
        "taken_back"
    } else if tries >= INVITE_TRIES {
        "too_many_tries"
    } else if expires <= now() {
        "expired"
    } else {
        "open"
    };
    Ok(json!({
        "id": r.get::<_, String>(0)?,
        "label": r.get::<_, Option<String>>(1)?,
        "created_at": fmt_time(r.get(2)?),
        "expires_at": fmt_time(expires),
        "state": state,
        "tries": tries,
    }))
}

/// `GET /admin/api/partners`: partners (not removed, plus the blocked ones), recent invites, our code.
async fn admin_list(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    crate::auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    sweep(&c)?;
    let code = our_code(&app, &c);
    let rows: Vec<Row> = c
        .prepare(&format!(
            "SELECT {COLS} FROM partners WHERE state!='removed' OR end_why='blocked' OR ended_at > ?1
             ORDER BY created_at DESC, rowid DESC LIMIT 500"
        ))?
        .query_map([now() - 7 * 86400], row(&app.key))?
        .collect::<Result<_, _>>()?;
    // A removed partner shows for 7 days (a blocked one always), one line per relay: the newest.
    let mut seen = std::collections::HashSet::new();
    let items: Vec<Value> = rows
        .iter()
        .filter(|r| seen.insert(r.relay_id.clone()))
        .map(|r| {
            let mut v = row_json(r, &code);
            v["offers"] = crate::fedlinks::offers(&c, r)?.into(); // links their admin offers (ORCH-3386)
            Ok(v)
        })
        .collect::<rusqlite::Result<_>>()?;
    let invites: Vec<Value> = c
        .prepare(
            "SELECT id, label, created_at, expires_at, used_at, cancelled_at, tries FROM partner_invites
             WHERE used_at IS NULL AND (cancelled_at IS NULL) AND expires_at > ?1 ORDER BY created_at DESC LIMIT 50",
        )?
        .query_map([now() - 7 * 86400], invite_json)?
        .collect::<Result<_, _>>()?;
    let blocked: Vec<Value> = c
        .prepare("SELECT relay_id, fingerprint, name, blocked_at FROM blocked_keys ORDER BY blocked_at DESC LIMIT 200")?
        .query_map([], |r| {
            Ok(json!({"relay_id": r.get::<_, String>(0)?, "code": r.get::<_, String>(1)?,
                "name": r.get::<_, Option<String>>(2)?, "blocked_at": fmt_time(r.get(3)?)}))
        })?
        .collect::<Result<_, _>>()?;
    Ok(Json(
        json!({"items": items, "invites": invites, "blocked": blocked, "our_code": code}),
    ))
}

/// `POST /admin/api/partners/invites` `{"label"?}`: a new one-time invite; the text is shown once.
async fn admin_invite(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    crate::auth::admin(&app, &h)?;
    let v = if body.is_empty() {
        json!({})
    } else {
        crate::api::parse_body(&body)?
    };
    let label = match v.get("label") {
        None | Some(Value::Null) => None,
        Some(Value::String(s)) if s.trim().is_empty() => None,
        Some(Value::String(s))
            if s.trim().chars().count() <= MAX_LABEL && !s.chars().any(char::is_control) =>
        {
            Some(s.trim().to_string())
        }
        _ => {
            return Err(invalid(format!(
                "The name for the invite is 1 to {MAX_LABEL} characters."
            )))
        }
    };
    let c = app.db.lock().unwrap();
    let me = me(&app, &c)?;
    let card = relaycard::verify_card(
        me.card_body.as_bytes(),
        &Expect {
            allow_loopback_http: test_loopback(),
            ..Default::default()
        },
    )
    .map_err(|_| internal("own card"))?;
    let id = rand_id("pi_", 10);
    let secret = rand_token("", 32);
    let t = now();
    c.execute(
        "INSERT INTO partner_invites(id, label, code_hash, created_at, expires_at) VALUES(?1,?2,?3,?4,?5)",
        params![id, label, token_hash(&secret), t, t + INVITE_TTL],
    )?;
    log(&c, None, "admin", "invite", "ok", &format!("invite {id}"));
    let text = invite_text(
        &card.origin,
        &me.relay_id,
        &card.fingerprint(),
        &id,
        &secret,
    );
    Ok((
        StatusCode::CREATED,
        Json(
            json!({"id": id, "label": label, "text": text, "our_code": card.fingerprint(),
            "origin": card.origin, "name": card.name, "expires_at": fmt_time(t + INVITE_TTL)}),
        ),
    ))
}

/// `DELETE /admin/api/partners/invites/:id`: take an invite back.
async fn admin_cancel_invite(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Json<Value>> {
    crate::auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    let n = c.execute(
        "UPDATE partner_invites SET cancelled_at=?2 WHERE id=?1 AND used_at IS NULL AND cancelled_at IS NULL",
        params![id, now()],
    )?;
    if n == 0 {
        return Err(not_found("No open invite with that id."));
    }
    log(
        &c,
        None,
        "admin",
        "invite_take_back",
        "ok",
        &format!("invite {id}"),
    );
    Ok(Json(json!({"ok": true})))
}

/// A row the admin's pasted invite may replace (ORCH-3769): still waiting, never confirmed by our admin, and under
/// another code than the invite's (the same code is the same relay: already connected or waiting). The paste is
/// the admin's own choice of whom to connect; a hello is not.
fn replaceable(r: &Row, invite_code: &str) -> bool {
    let norm = |s: &str| {
        s.chars()
            .filter(|c| !c.is_whitespace() && *c != '-')
            .map(|c| c.to_ascii_uppercase())
            .collect::<String>()
    };
    r.state == "waiting"
        && !r.ours_ok
        && norm(&msgsig::fingerprint(&r.sign_key)) != norm(invite_code)
}

/// `POST /admin/api/partners/accept` `{"invite": "<text>"}`: we got an invite. Checks their card against the
/// invite, sends our hello; both relays now wait for both admins to confirm the codes.
async fn admin_accept_invite(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    crate::auth::admin(&app, &h)?;
    let v = crate::api::parse_body(&body)?;
    let inv = v
        .get("invite")
        .and_then(Value::as_str)
        .and_then(parse_invite)
        .ok_or_else(|| invalid("This is not an invite text. Copy the whole text their admin sent, from orch-partner: to the end."))?;
    {
        let c = app.db.lock().unwrap();
        sweep(&c)?;
        let me = me(&app, &c)?;
        if inv.relay_id == me.relay_id {
            return Err(invalid(
                "This invite is from your own relay. Send it to the other relay's admin.",
            ));
        }
        if let Some(r) = live_by_relay(&c, &app.key, &inv.relay_id)? {
            if !replaceable(&r, &inv.fingerprint) {
                return Err(conflict("You are already connected to this relay, or waiting for it. If their relay has a new code, remove it first."));
            }
        }
    }
    let (card, their_body) = fetch_card(&inv).await?;
    let (id, hello_body, replaced) = {
        let c = app.db.lock().unwrap();
        let me = me(&app, &c)?;
        if let Some(at) = blocked_at(&c, &card.sign_key)? {
            log(&c, None, "admin", "accept_invite", "refused", "blocked key");
            return Err(refuse(
                StatusCode::FORBIDDEN,
                "blocked",
                format!("You blocked this relay's code on {}. It cannot connect again with the same code.", fmt_time(at)),
            ));
        }
        if card.sign_key == me.sign_public {
            return Err(invalid("This invite is from your own relay."));
        }
        if live_by_key(&c, &card.sign_key)? {
            return Err(conflict(
                "You are already connected to this relay, or waiting for it.",
            ));
        }
        // ORCH-3769: a row with this relay id under another code that you never confirmed is replaced by the
        // invite you chose to paste (it comes back if their relay refuses this one).
        let replaced = match live_by_relay(&c, &app.key, &card.relay_id)? {
            Some(r) if replaceable(&r, &inv.fingerprint) => Some(r),
            Some(_) => {
                return Err(conflict(
                    "You are already connected to this relay, or waiting for it. If their relay has a new code, remove it first.",
                ))
            }
            None => None,
        };
        let mut nonce = [0u8; 16];
        rand::RngCore::fill_bytes(&mut rand::rngs::OsRng, &mut nonce);
        let hv = json!({"v": 1, "type": "relay-hello", "invite_id": inv.invite_id, "a_relay_id": card.relay_id,
            "a_sign_key": b64(&card.sign_key), "b_card_sha256": sha_b64(&me.card_bytes), "created_ms": now_ms(),
            "nonce": b64(&nonce)});
        let hb = compact(&HELLO_FIELDS, &hv);
        let our: Value = serde_json::from_str(&me.card_body).map_err(|_| internal("own card"))?;
        let id = rand_id("pt_", 10);
        let tx = c.unchecked_transaction()?;
        if let Some(r) = &replaced {
            let was = r.card.as_ref().map(|c| c.origin.as_str()).unwrap_or("?");
            let n = tx.execute(
                "UPDATE partners SET state='removed', ended_at=?2, end_why='removed_by_you'
                    WHERE id=?1 AND state='waiting' AND ours_ok=0",
                params![r.id, now()],
            )?;
            if n != 1 {
                // confirmed or changed while their card was fetched
                return Err(conflict(
                    "You are already connected to this relay, or waiting for it. If their relay has a new code, remove it first.",
                ));
            }
            log(
                &tx,
                Some(&r.id),
                "admin",
                "remove",
                "ok",
                &format!(
                    "replaced by the invite you pasted from {}: same relay id, another code (this one was at {was})",
                    card.origin
                ),
            );
        }
        tx.execute(
            "INSERT INTO partners(id, conn_id, relay_id, sign_key, card, role, invite_id, our_card_sha, their_card_sha,
                state, created_at) VALUES(?1,?2,?3,?4,?5,'invitee',?6,?7,?8,'waiting',?9)",
            params![
                id,
                sha_b64(&hb),
                card.relay_id,
                card.sign_key.to_vec(),
                crypto::seal(&app.key, &card_aad(&id), &their_body),
                inv.invite_id,
                sha_b64(&me.card_bytes),
                sha_b64(&card.bytes),
                now()
            ],
        )?;
        tx.commit()?;
        let body = json!({"invite_id": inv.invite_id, "secret": inv.secret, "card": our["card"], "card_sig": our["sig"],
            "hello": b64(&hb), "sig": sign(&me, "relay-hello", &hb)});
        (id, body, replaced.map(|r| r.id))
    };
    let res = post_to(&inv.origin, "/fed/v1/hello", &hello_body).await;
    let c = app.db.lock().unwrap();
    match res {
        Ok((200, _)) => {
            c.execute(
                "UPDATE partners SET last_ok_at=?2 WHERE id=?1",
                params![id, now()],
            )?;
            log(&c, Some(&id), "out", "hello", "ok", "");
            let r = get_row(&c, &app.key, &id)?.ok_or_else(|| internal("row gone"))?;
            Ok((StatusCode::CREATED, Json(row_json(&r, &our_code(&app, &c)))))
        }
        Err(e) if !never_sent(&e) => {
            // ORCH-3728: the hello may have reached them (no answer in time, a broken connection): their relay may
            // have taken the invite and keep us waiting. Our row stays waiting, so both sides still agree.
            let msg = format!("Their relay did not answer ({e}), so it is not known whether it took the invite. The partner stays waiting here: if their admin sees you, confirm the codes; if not, remove it and ask for a new invite.");
            c.execute(
                "UPDATE partners SET last_fail=?2 WHERE id=?1",
                params![id, e],
            )?;
            log(&c, Some(&id), "out", "hello", "failed", &e);
            Err(refuse(StatusCode::BAD_GATEWAY, "no_answer", msg))
        }
        Ok((s, _)) if s >= 500 => {
            let msg = format!("Their relay had a problem ({s}), so it is not known whether it took the invite. The partner stays waiting here: if their admin sees you, confirm the codes; if not, remove it and ask for a new invite.");
            c.execute(
                "UPDATE partners SET last_fail=?2 WHERE id=?1",
                params![id, format!("their relay answered {s}")],
            )?;
            log(&c, Some(&id), "out", "hello", "failed", &format!("{s}"));
            Err(refuse(StatusCode::BAD_GATEWAY, "no_answer", msg))
        }
        other => {
            c.execute("DELETE FROM partners WHERE id=?1", [&id])?;
            if let Some(old) = &replaced {
                // our new row is gone: the row it replaced comes back as it was
                c.execute(
                    "UPDATE OR IGNORE partners SET state='waiting', ended_at=NULL, end_why=NULL WHERE id=?1",
                    [old],
                )?;
                log(
                    &c,
                    Some(old),
                    "admin",
                    "remove",
                    "undone",
                    "the invite that replaced it was refused",
                );
            }
            let (status, code, msg) = match &other {
                Ok((s, v)) => {
                    let code = if *s == 404 {
                        "not_found".to_string()
                    } else {
                        peer_code(v).to_string()
                    };
                    let msg = match code.as_str() {
                        "invite_gone" | "not_found" => "This invite is not valid any more (used, taken back or run out). Ask their admin for a new one.".to_string(),
                        "bad_code" => "Their relay says the invite text is wrong. Copy it again from their admin.".to_string(),
                        "blocked" => "Their relay has blocked your relay's code.".to_string(),
                        "clock" => "The clocks of the two relays differ by more than 5 minutes. Set the server's clock.".to_string(),
                        "already_partner" => "Their relay already has your relay as a partner. Ask their admin to remove it first.".to_string(),
                        "relay_id_taken" => "Their relay already has a partner with your relay id under another code. Send their admin an invite from your relay instead.".to_string(),
                        _ => format!("Their relay refused the invite ({code}). Ask their admin for a new invite."),
                    };
                    (StatusCode::BAD_GATEWAY, "refused_by_them", msg)
                }
                Err(e) => (
                    StatusCode::BAD_GATEWAY,
                    "not_reachable",
                    format!("Their relay could not be reached ({e}). Try again."),
                ),
            };
            log(&c, None, "out", "hello", "failed", &msg);
            Err(refuse(status, code, msg))
        }
    }
}

/// `GET /admin/api/partners/:id`: one partner with its last 20 log lines.
async fn admin_get(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Json<Value>> {
    crate::auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    sweep(&c)?;
    let r = get_row(&c, &app.key, &id)?.ok_or_else(|| not_found("No such partner."))?;
    let mut v = row_json(&r, &our_code(&app, &c));
    v["log"] = log_lines(&c, Some(&id), 20)?.into();
    v["links"] = crate::fedlinks::list_json(&c, &r)?.into();
    v["items"] = crate::fed::counts(&c, &id);
    Ok(Json(v))
}

fn log_lines(c: &Connection, partner: Option<&str>, limit: i64) -> rusqlite::Result<Vec<Value>> {
    let mut st = c.prepare(
        "SELECT seq, at, partner, dir, type, result, why, from_addr, to_addr, size FROM fed_log WHERE (?1 IS NULL OR partner=?1)
         ORDER BY seq DESC LIMIT ?2",
    )?;
    let rows = st
        .query_map(params![partner, limit], |r| {
            Ok(json!({"seq": r.get::<_, i64>(0)?, "at": fmt_time(r.get(1)?), "partner": r.get::<_, Option<String>>(2)?,
                "dir": r.get::<_, String>(3)?, "type": r.get::<_, String>(4)?, "result": r.get::<_, String>(5)?,
                "why": r.get::<_, Option<String>>(6)?, "from": r.get::<_, Option<String>>(7)?,
                "to": r.get::<_, Option<String>>(8)?, "size": r.get::<_, Option<i64>>(9)?}))
        })?
        .collect();
    rows
}

/// A CSV cell: quoted, and a leading `= + - @` (or tab / CR) made harmless for spreadsheets.
pub fn csv_cell(s: &str) -> String {
    let s = if s.starts_with(['=', '+', '-', '@', '\t', '\r']) {
        format!("'{s}")
    } else {
        s.to_string()
    };
    format!("\"{}\"", s.replace('"', "\"\""))
}

/// Most lines in the partner log file (the newest).
pub const LOG_CSV_MAX: i64 = 100_000;

/// `GET /admin/api/partners/log.csv`: the whole partner log (no content, ever).
async fn admin_log_csv(State(app): State<AppState>, h: HeaderMap) -> Res<impl IntoResponse> {
    crate::auth::admin(&app, &h)?;
    // ORCH-3730: the rows are read under the lock, the file is built after it; a cut log says so in its last line
    let lines = log_lines(&app.db.lock().unwrap(), None, LOG_CSV_MAX + 1)?;
    let cut = lines.len() as i64 > LOG_CSV_MAX;
    let mut out = String::from("time,partner,direction,what,from,to,size,result,why\n");
    for l in lines.iter().take(LOG_CSV_MAX as usize).rev() {
        let s = |k: &str| l[k].as_str().unwrap_or("").to_string();
        out.push_str(
            &[
                s("at"),
                s("partner"),
                s("dir"),
                s("type"),
                s("from"),
                s("to"),
                l["size"]
                    .as_i64()
                    .map(|n| n.to_string())
                    .unwrap_or_default(),
                s("result"),
                s("why"),
            ]
            .iter()
            .map(|x| csv_cell(x))
            .collect::<Vec<_>>()
            .join(","),
        );
        out.push('\n');
    }
    if cut {
        out.push_str(&format!(
            ",,,,,,,cut,\"Only the newest {LOG_CSV_MAX} lines are in this file.\"\n"
        ));
    }
    Ok((
        [
            (header::CONTENT_TYPE, "text/csv; charset=utf-8"),
            (
                header::CONTENT_DISPOSITION,
                "attachment; filename=\"partner-log.csv\"",
            ),
        ],
        out,
    ))
}

fn state_body(me: &Me, r: &Row, st: &str, created_ms: i64) -> Value {
    let v = json!({"v": 1, "type": "relay-state", "conn_id": r.conn_id, "from_relay": me.relay_id,
        "to_relay": r.relay_id, "state": st, "created_ms": created_ms});
    let b = compact(&STATE_FIELDS, &v);
    json!({"note": b64(&b), "sig": sign(me, "relay-state", &b)})
}

fn accept_body(me: &Me, r: &Row) -> Value {
    let (a, b) = if r.role == "inviter" {
        (&r.our_card_sha, &r.their_card_sha)
    } else {
        (&r.their_card_sha, &r.our_card_sha)
    };
    let v = json!({"v": 1, "type": "relay-accept", "conn_id": r.conn_id, "invite_id": r.invite_id,
        "from_relay": me.relay_id, "to_relay": r.relay_id, "a_card_sha256": a, "b_card_sha256": b,
        "created_ms": now_ms()});
    let bytes = compact(&ACCEPT_FIELDS, &v);
    json!({"accept": b64(&bytes), "sig": sign(me, "relay-accept", &bytes)})
}

/// `POST /admin/api/partners/:id/<confirm|pause|resume|remove|block>`. The change on our side is made first and at
/// once, also when this relay's own keys are lost (then the other relay cannot be told: `told: false`); then the
/// other relay is told.
async fn admin_action(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((id, action)): Path<(String, String)>,
) -> Res<Json<Value>> {
    crate::auth::admin(&app, &h)?;
    if action == "retry" {
        // ORCH-3385: Try again now: every waiting text for this partner is due now
        let v = {
            let c = app.db.lock().unwrap();
            sweep(&c)?;
            let r = get_row(&c, &app.key, &id)?.ok_or_else(|| not_found("No such partner."))?;
            crate::fed::retry_now(&c, &id)?;
            let mut v = row_json(&r, &our_code(&app, &c));
            v["items"] = crate::fed::counts(&c, &id);
            v
        };
        crate::fed::wake(&app, &id);
        return Ok(Json(v));
    }
    let note = {
        let c = app.db.lock().unwrap();
        sweep(&c)?;
        let r = get_row(&c, &app.key, &id)?.ok_or_else(|| not_found("No such partner."))?;
        // Our keys are needed only to tell them; a local Remove, Block or Pause never waits for them.
        let me = me(&app, &c);
        let origin = r
            .card
            .as_ref()
            .map(|c| c.origin.clone())
            .unwrap_or_default();
        let t = now();
        let live = r.state != "removed";
        // A state note's time only moves forward, also for two clicks in one millisecond.
        let next_ms = |c: &Connection| -> rusqlite::Result<i64> {
            let ms = now_ms().max(r.us_note_ms + 1);
            c.execute(
                "UPDATE partners SET us_note_ms=?2 WHERE id=?1",
                params![id, ms],
            )?;
            Ok(ms)
        };
        let what: Option<(&'static str, &'static str)> = match action.as_str() {
            "confirm" => {
                if !live {
                    return Err(conflict(
                        "This partner was removed. Connect again with a new invite.",
                    ));
                }
                if r.card.is_none() || blocked_at(&c, &r.sign_key)?.is_some() {
                    return Err(conflict(
                        "This partner cannot be confirmed: its code is blocked or its stored card cannot be read. Remove it.",
                    ));
                }
                if let Err(e) = &me {
                    // Without our keys they would never get our accept: do not mark anything.
                    return Err(conflict(e.message.clone()));
                }
                let active = r.theirs_ok;
                c.execute(
                    "UPDATE partners SET ours_ok=1, state=?2, accepted_at=COALESCE(accepted_at, ?3), accept_due_at=?4 WHERE id=?1",
                    params![id, if active || r.state == "active" { "active" } else { "waiting" }, active.then_some(t), t],
                )?;
                log(&c, Some(&id), "admin", "confirm", "ok", "codes match");
                Some(("/fed/v1/accept", "accept"))
            }
            "pause" | "resume" => {
                if r.state != "active" {
                    return Err(conflict(
                        "Only a connected partner can be paused or resumed.",
                    ));
                }
                let p = action == "pause";
                let st = if p { "paused" } else { "resumed" };
                // ORCH-5026: like Remove, the note is due before it is sent; it takes the place of an older one
                c.execute(
                    "UPDATE partners SET paused_us=?2, pending_note=?3, note_due_at=?4 WHERE id=?1",
                    params![id, p as i64, st, t],
                )?;
                log(&c, Some(&id), "admin", &action, "ok", "");
                Some(("/fed/v1/state", st))
            }
            "remove" => {
                if !live {
                    return Err(conflict("This partner is already removed."));
                }
                // ORCH-3988: the note is due from this moment, so a restart during the send or missing keys
                // still leave it for `retry_notes`
                c.execute(
                    "UPDATE partners SET state='removed', ended_at=?2, end_why='removed_by_you', pending_note='removed' WHERE id=?1",
                    params![id, t],
                )?;
                log(&c, Some(&id), "admin", "remove", "ok", "");
                Some(("/fed/v1/state", "removed"))
            }
            "block" => {
                let name = r.card.as_ref().map(|c| c.name.clone());
                c.execute(
                    "INSERT INTO blocked_keys(key, relay_id, fingerprint, name, blocked_at, reason) VALUES(?1,?2,?3,?4,?5,'admin')
                     ON CONFLICT(key) DO NOTHING",
                    params![key_hash(&r.sign_key), r.relay_id, msgsig::fingerprint(&r.sign_key), name, t],
                )?;
                // Every partner row with this key ends, not only this one.
                // ORCH-3988: like Remove, the note to them is due before it is sent
                c.execute(
                    "UPDATE partners SET state='removed', ended_at=?2, end_why='blocked',
                        pending_note=CASE WHEN id=?1 AND state!='removed' THEN 'removed' ELSE pending_note END
                     WHERE (id=?1 OR sign_key=?3) AND (state!='removed' OR id=?1)",
                    params![id, t, r.sign_key.to_vec()],
                )?;
                log(&c, Some(&id), "admin", "block", "ok", "");
                live.then_some(("/fed/v1/state", "removed"))
            }
            _ => return Err(not_found("Unknown action.")),
        };
        // ORCH-3385: texts waiting for a partner that was just removed or blocked are dropped at once
        crate::fed::sweep(&c)?;
        crate::fed::tell_senders(&app, &c)?;
        if r.state == "active" {
            crate::fedlinks::hint(&app, &c, &id)?; // ORCH-3386
        }
        match (what, me) {
            (None, _) => None,
            (Some((path, typ)), Ok(me)) => {
                let (body, ms) = if path == "/fed/v1/accept" {
                    (accept_body(&me, &r), 0)
                } else {
                    let ms = next_ms(&c)?;
                    (state_body(&me, &r, typ, ms), ms)
                };
                Some(Note {
                    origin,
                    path,
                    typ,
                    body,
                    ms,
                })
            }
            (Some((_, typ)), Err(e)) => {
                let why = format!("this relay cannot sign: {}", e.message);
                c.execute(
                    "UPDATE partners SET last_fail=?2 WHERE id=?1",
                    params![id, why],
                )?;
                log(&c, Some(&id), "out", typ, "failed", &why);
                None
            }
        }
    };
    let told = match note {
        Some(n) => deliver(&app, &id, n).await,
        None => false,
    };
    let c = app.db.lock().unwrap();
    let r = get_row(&c, &app.key, &id)?.ok_or_else(|| internal("row gone"))?;
    let mut v = row_json(&r, &our_code(&app, &c));
    v["told"] = told.into();
    Ok(Json(v))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// ORCH-3987 review: a read never stores a key; past WINDOW_KEYS_MAX a new key is not counted (the map does
    /// not grow, nobody else is refused); an IPv6 host counts as its /64, an IPv4-mapped address as IPv4.
    #[test]
    fn the_per_source_counters_stay_bounded() {
        static W: std::sync::OnceLock<Minutes> = std::sync::OnceLock::new();
        assert!(window(&W, "r", "a", 0, 1));
        assert!(W.get().unwrap().lock().unwrap().1.is_empty());
        for i in 0..WINDOW_KEYS_MAX {
            assert!(window(&W, "r", &i.to_string(), 1, 1));
        }
        assert!(
            window(&W, "r", "new", 1, 0),
            "full: a new key is not counted"
        );
        assert_eq!(W.get().unwrap().lock().unwrap().1.len(), WINDOW_KEYS_MAX);
        assert!(!window(&W, "r", "0", 1, 1), "a known key still counts");
        assert_eq!(addr_group("::ffff:203.0.113.7"), "203.0.113.7");
        assert_eq!(
            addr_group("2001:db8:1:2:aaaa::1"),
            addr_group("2001:db8:1:2:bbbb::9")
        );
        assert_ne!(addr_group("2001:db8:1:2::1"), addr_group("2001:db8:1:3::1"));
        assert_eq!(addr_group("203.0.113.7"), "203.0.113.7");
    }

    /// ORCH-3988: a call refused before it went out (address not allowed, name not found) is told apart from one
    /// that may have reached them, so a hello that was never sent does not keep the partner waiting for 24 h.
    #[tokio::test]
    async fn a_call_refused_before_sending_is_marked_never_sent() {
        let e = post_to("http://localhost:1", "/fed/v1/hello", &json!({}))
            .await
            .unwrap_err();
        assert!(never_sent(&e), "{e}");
        assert!(never_sent(NO_CONNECT));
        assert!(!never_sent("no answer within 10 s"));
        assert!(!never_sent("the connection broke off"));
    }
}
