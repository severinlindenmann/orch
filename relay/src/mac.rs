//! Companion uses my Mac, the relay part (ORCH-4450; design note of ORCH-4449, relay-api.md "A person's Mac").
//!
//! - A Mac is a device of kind `computer` in `phones` (a `ph_…` id), tied to one person from the start, with its
//!   keys in `computers`. Its stored workspace list stays empty, so it never joins the chat feed, fan-out or pushes;
//!   `auth::phone` refuses its token. It only takes `mac` requests and sends `mac_result` / `mac_check` messages.
//! - Sign-in: the relay's sign-in pages with PKCE as a public client (`/v1/computer/signin`, `/v1/computer/token`),
//!   callback `orch-companion://signin/back`, the authenticator code typed in this sign-in (an outside account only
//!   with the relay's own code after it). The sign key is registered only there.
//! - Every Mac call carries `X-Orch-Mac-Sig`: its sign key's signature over method, path, body hash and time
//!   (60 s), each signature taken once.
//! - Reach: the person is an **owner** of the workspace, the admin switch "May use a person's Mac" is on, the
//!   workspace turned This Mac on, and the person ticked it on the Mac. Checked on every call and delivery.
//! - Requests live 2 minutes until the Mac takes them (`ack`); then the relay writes `not_delivered` (a hint, not
//!   signed). Rows and files live at most 1 day. Sealed files sit in `mac-blobs/` (left out of backups).
//! - The relay sees who, which action, when and how big; never arguments, results or files (HPKE, sealed before
//!   they reach it).
use crate::api::parse_body;
use crate::error::*;
use crate::msgsig::{self, SigError};
use crate::state::AppState;
use crate::util::*;
use crate::{auth, macsig, store};
use axum::body::{Body, Bytes};
use axum::extract::{ConnectInfo, Path, Query, State};
use axum::http::{header, HeaderMap, HeaderValue, Method, StatusCode, Uri};
use axum::response::sse::{Event, KeepAlive, Sse};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post, put};
use axum::{Json, Router};
use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
use base64::Engine;
use futures_util::StreamExt;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::convert::Infallible;
use std::net::SocketAddr;
use std::time::Duration;

/// `signin_flows.workspace` of a Mac's own sign-in.
pub const MAC_FLOW: &str = "relay:mac";
/// The only address a Mac sign-in goes back to (ASWebAuthenticationSession hands it to Companion alone).
pub const CALLBACK: &str = "orch-companion://signin/back";
pub const CALLBACK_SCHEME: &str = "orch-companion:";
/// A request lives this long until the Mac takes it.
pub const REQ_LIFE_MS: i64 = 120_000;
/// A signed Mac call's time may be this far off; a seen signature is kept this long and refused again.
pub const SIG_SKEW: i64 = 60;
pub const SIG_KEEP: i64 = 120;
/// Rows and files live at most this long; a file no message names goes after `ORPHAN_SECS`.
pub const KEEP_SECS: i64 = 86_400;
pub const ORPHAN_SECS: i64 = 3_600;
/// Sealed plaintext at most 25 MB per file, 64 KB inline; the sealed form adds "OMS1", enc and the tag.
pub const MAX_PLAIN_FILE: usize = 25 * 1024 * 1024;
pub const MAX_PLAIN_INLINE: usize = 64 * 1024;
pub const SEAL_OVERHEAD: usize = 4 + 65 + 16;
pub const MAGIC: &[u8; 4] = b"OMS1";
/// Uploads at once per sender, and how long one may take.
pub const UPLOADS_PER_SENDER: usize = 2;
pub const UPLOAD_SECS: u64 = 300;
/// Sign-in starts per client address per hour.
pub const SIGNINS_PER_HOUR: i64 = 10;
/// Open Mac sign-ins in all; a full list drops one (`signin::make_room`).
pub const FLOWS_OPEN: i64 = 500;
/// A sign-in flow of a Mac lives this long (as every flow).
const LIVE_STREAMS: u32 = 2;

pub const ACTIONS: [&str; 19] = [
    "mac.status",
    "mac.screenshot",
    "mac.whats_open",
    "mac.open_url",
    "mac.open_file",
    "mac.files_list",
    "mac.files_find",
    "mac.files_read",
    "mac.files_get",
    "mac.files_put",
    "mac.clipboard_set",
    "mac.clipboard_get",
    "mac.tell",
    "mac.cancel",
    "mac.check",
    // wave 2 (ORCH-4580): a watched session for mouse and keyboard
    "mac.session",
    "mac.control",
    "mac.screen_read",
    "mac.session_end",
];
/// Not counted in the limits (cancel ends a card; check is the key check before a workspace is ticked; session_end
/// ends a session).
const FREE_ACTIONS: [&str; 3] = ["mac.cancel", "mac.check", "mac.session_end"];
/// Steps and reads inside a session the Mac allowed: their own bucket (`ctl_per_minute`, `ctl_per_day`), not the
/// day count of the other actions, so one session does not use up the day. The Mac only runs them inside a running
/// session; the relay cannot see sessions and only counts.
const SESSION_ACTIONS: [&str; 2] = ["mac.control", "mac.screen_read"];
const RESULT_STATUS: [&str; 5] = ["done", "refused", "failed", "expired", "cancelled"];
const DECIDED: [&str; 4] = ["rule", "once", "always", "off"];

pub(crate) static UPLOADS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(8);

// ---------- limits ----------

/// The relay's limits (design note §6), a setting of the relay admin (`/admin/api/mac-limits`).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Limits {
    pub pair_per_minute: i64,
    pub pair_per_day: i64,
    pub mac_per_day: i64,
    pub bytes_per_day: i64,
    pub ctl_per_minute: i64,
    pub ctl_per_day: i64,
}

pub const DEFAULT_LIMITS: Limits = Limits {
    pair_per_minute: 30,
    pair_per_day: 300,
    mac_per_day: 600,
    bytes_per_day: 1024 * 1024 * 1024,
    ctl_per_minute: 60,
    ctl_per_day: 1500,
};
const LIMITS_KEY: &str = "mac_limits";

pub fn limits(c: &Connection) -> Limits {
    let v: Option<Vec<u8>> = c
        .query_row("SELECT v FROM settings WHERE k=?1", [LIMITS_KEY], |r| {
            r.get(0)
        })
        .optional()
        .ok()
        .flatten();
    let Some(v) = v.and_then(|b| serde_json::from_slice::<Value>(&b).ok()) else {
        return DEFAULT_LIMITS;
    };
    let n = |k: &str, d: i64| v[k].as_i64().filter(|n| *n >= 1).unwrap_or(d);
    Limits {
        pair_per_minute: n("pair_per_minute", DEFAULT_LIMITS.pair_per_minute),
        pair_per_day: n("pair_per_day", DEFAULT_LIMITS.pair_per_day),
        mac_per_day: n("mac_per_day", DEFAULT_LIMITS.mac_per_day),
        bytes_per_day: n("bytes_per_day", DEFAULT_LIMITS.bytes_per_day),
        ctl_per_minute: n("ctl_per_minute", DEFAULT_LIMITS.ctl_per_minute),
        ctl_per_day: n("ctl_per_day", DEFAULT_LIMITS.ctl_per_day),
    }
}

fn limits_json(l: &Limits) -> Value {
    json!({"pair_per_minute": l.pair_per_minute, "pair_per_day": l.pair_per_day,
        "mac_per_day": l.mac_per_day, "bytes_per_day": l.bytes_per_day,
        "ctl_per_minute": l.ctl_per_minute, "ctl_per_day": l.ctl_per_day})
}

/// A refusal with the seconds to wait (`429 rate_limited`, `retry_after`, `Retry-After`).
pub enum MacErr {
    Api(ApiError),
    Limited(i64, &'static str),
}

impl From<ApiError> for MacErr {
    fn from(e: ApiError) -> Self {
        MacErr::Api(e)
    }
}

impl From<rusqlite::Error> for MacErr {
    fn from(e: rusqlite::Error) -> Self {
        MacErr::Api(e.into())
    }
}

impl IntoResponse for MacErr {
    fn into_response(self) -> Response {
        match self {
            MacErr::Api(e) => e.into_response(),
            MacErr::Limited(secs, what) => {
                let secs = secs.max(1);
                let mut r = (
                    StatusCode::TOO_MANY_REQUESTS,
                    Json(json!({"error": "rate_limited", "retry_after": secs,
                        "message": format!("{what} Wait {secs} s.")})),
                )
                    .into_response();
                if let Ok(v) = HeaderValue::from_str(&secs.to_string()) {
                    r.headers_mut().insert(header::RETRY_AFTER, v);
                }
                r
            }
        }
    }
}

pub(crate) type MRes<T> = Result<T, MacErr>;

pub(crate) fn err(status: StatusCode, code: &'static str, m: impl Into<String>) -> ApiError {
    ApiError {
        status,
        code,
        message: m.into(),
    }
}

fn not_reachable() -> ApiError {
    err(
        StatusCode::FORBIDDEN,
        "not_reachable",
        "This Mac cannot be reached from this workspace now.",
    )
}

pub(crate) fn sig_refused(e: SigError) -> ApiError {
    let status = match e {
        SigError::Replayed => StatusCode::CONFLICT,
        SigError::WrongSender => StatusCode::FORBIDDEN,
        _ => StatusCode::UNPROCESSABLE_ENTITY,
    };
    err(
        status,
        e.code(),
        "The signed message is refused by the relay's first check.",
    )
}

// ---------- tables ----------

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    for col in [
        "mac_on INTEGER NOT NULL DEFAULT 0",
        "mac_by TEXT",
        "mac_at INTEGER",
        "mac_ws_on INTEGER NOT NULL DEFAULT 0",
        "mac_ws_at INTEGER",
        "mac_seal TEXT",
        "mac_seal_ms INTEGER",
    ] {
        crate::store::add_column(c, "workspaces", col)?;
    }
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS computers(id TEXT PRIMARY KEY, person TEXT NOT NULL, gen INTEGER NOT NULL,
            sign_key TEXT NOT NULL, seal TEXT, seal_ms INTEGER, ticked TEXT NOT NULL DEFAULT '[]',
            created_at INTEGER NOT NULL, signed_in_at INTEGER);
        CREATE UNIQUE INDEX IF NOT EXISTS computers_key ON computers(sign_key);
        CREATE TABLE IF NOT EXISTS computer_blocks(person TEXT NOT NULL, sign_key TEXT NOT NULL, name TEXT NOT NULL,
            at INTEGER NOT NULL, PRIMARY KEY(person, sign_key));
        CREATE TABLE IF NOT EXISTS computer_flows(flow TEXT PRIMARY KEY, name TEXT NOT NULL, sign_key TEXT NOT NULL,
            created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS mac_sigs(hash TEXT PRIMARY KEY, at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS mac_msgs(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL, from_addr TEXT NOT NULL, to_addr TEXT NOT NULL, action TEXT, reply_to TEXT,
            status TEXT, envelope TEXT, digest TEXT, blob_id TEXT, size INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL, expires_ms INTEGER, taken_at INTEGER, answered INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS mac_msgs_to ON mac_msgs(to_addr, kind);
        CREATE INDEX IF NOT EXISTS mac_msgs_reply ON mac_msgs(reply_to);
        CREATE TABLE IF NOT EXISTS mac_blobs(id TEXT PRIMARY KEY, uploader TEXT NOT NULL, size INTEGER NOT NULL,
            sha256 TEXT NOT NULL, created_at INTEGER NOT NULL, named_by TEXT);
        CREATE TABLE IF NOT EXISTS mac_counts(at INTEGER NOT NULL, kind TEXT NOT NULL, ws TEXT NOT NULL,
            mac TEXT NOT NULL, n INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS mac_counts_at ON mac_counts(at);",
    )?;
    Ok(())
}

pub fn blob_dir(app: &AppState) -> std::path::PathBuf {
    app.cfg.data_dir.join("mac-blobs")
}

pub(crate) fn blob_path(app: &AppState, id: &str) -> std::path::PathBuf {
    blob_dir(app).join(id)
}

/// Drop what ran out: seen signatures, counters, ended flows, rows and files older than a day, files no message
/// named within an hour, and the data of Macs that are gone. Returns the files to delete (outside the lock).
pub fn purge(c: &Connection, at: i64) -> Vec<String> {
    let _ = c.execute("DELETE FROM mac_sigs WHERE at<?1", [at - SIG_KEEP]);
    let _ = c.execute("DELETE FROM mac_counts WHERE at<?1", [at - 86_400]);
    let _ = c.execute(
        "DELETE FROM computer_flows WHERE created_at<?1",
        [at - crate::signin::FLOW_SECS - 60],
    );
    let _ = c.execute("DELETE FROM mac_msgs WHERE created_at<?1", [at - KEEP_SECS]);
    let _ = c.execute(
        "DELETE FROM computers WHERE id NOT IN (SELECT id FROM phones)",
        [],
    );

    let gone: Vec<String> = c
        .prepare(
            "DELETE FROM mac_blobs WHERE created_at<?1 OR (named_by IS NULL AND created_at<?2)
             OR (named_by IS NOT NULL AND named_by NOT IN (SELECT id FROM mac_msgs)) RETURNING id",
        )
        .and_then(|mut st| {
            st.query_map(params![at - KEEP_SECS, at - ORPHAN_SECS], |r| r.get(0))?
                .collect()
        })
        .unwrap_or_default();
    gone
}

/// Files in `mac-blobs/` no row names any more (left behind by a crash or an older version). A file is written just
/// before its row, so only one older than an hour counts.
pub fn stray_files(c: &Connection, dir: &std::path::Path, at: i64) -> Vec<String> {
    let Ok(list) = std::fs::read_dir(dir) else {
        return vec![];
    };
    list.flatten()
        .filter(|f| {
            f.metadata()
                .and_then(|m| m.modified())
                .ok()
                .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
                .is_some_and(|t| (t.as_secs() as i64) < at - ORPHAN_SECS)
        })
        .filter_map(|f| f.file_name().into_string().ok())
        .filter(|id| {
            // any doubt (a database error) keeps the file
            c.query_row(
                "SELECT EXISTS(SELECT 1 FROM mac_blobs WHERE id=?1)",
                [id],
                |r| r.get::<_, bool>(0),
            )
            .is_ok_and(|known| !known)
        })
        .collect()
}

pub(crate) async fn delete_files(app: &AppState, ids: Vec<String>) {
    for id in ids {
        let _ = tokio::fs::remove_file(blob_path(app, &id)).await;
    }
}

// ---------- reach ----------

/// The workspaces a person's Mac may be reached from before ticking (rules 1-3): an owner right, the admin's switch,
/// This Mac on in the workspace, the person's devices switch. Sorted by name.
pub fn reach_before_tick(c: &Connection, person: &str) -> rusqlite::Result<Vec<String>> {
    if !crate::webapp::devices_on(c, person)? {
        return Ok(vec![]);
    }
    let mut st = c.prepare(
        "SELECT w.id FROM person_rights r JOIN workspaces w ON w.id=r.workspace
         WHERE r.person=?1 AND r.access='owner' AND w.mac_on=1 AND w.mac_ws_on=1
         ORDER BY w.name COLLATE NOCASE, w.id",
    )?;
    let out = st
        .query_map([person], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    Ok(out)
}

/// The Mac as it stands: signed in (token), its person still at the same generation and not blocked.
struct Mac {
    id: String,
    name: String,
    person: String,
    sign_key: Vec<u8>,
    ticked: Vec<String>,
    has_seal: bool,
}

fn mac_row(c: &Connection, id: &str) -> rusqlite::Result<Option<Mac>> {
    let row: Option<(String, String, i64, String, String, bool, i64)> = c
        .query_row(
            "SELECT p.name, m.person, m.gen, m.sign_key, m.ticked, m.seal IS NOT NULL, pe.gen
             FROM phones p JOIN computers m ON m.id=p.id JOIN people pe ON pe.id=m.person
             WHERE p.id=?1 AND p.kind='computer' AND p.token_hash IS NOT NULL AND p.person_id=m.person",
            [id],
            |r| {
                Ok((
                    r.get(0)?,
                    r.get(1)?,
                    r.get(2)?,
                    r.get(3)?,
                    r.get(4)?,
                    r.get(5)?,
                    r.get(6)?,
                ))
            },
        )
        .optional()?;
    let Some((name, person, gen, key, ticked, has_seal, pgen)) = row else {
        return Ok(None);
    };
    if gen != pgen || blocked(c, &person, &key)? {
        return Ok(None);
    }
    Ok(Some(Mac {
        id: id.to_string(),
        name,
        person,
        sign_key: hex::decode(&key).unwrap_or_default(),
        ticked: store::parse_list(&ticked),
        has_seal,
    }))
}

/// A blocked key is refused for everyone, also after its person is gone, until the admin unblocks it.
fn blocked(c: &Connection, _person: &str, key_hex: &str) -> rusqlite::Result<bool> {
    c.query_row(
        "SELECT EXISTS(SELECT 1 FROM computer_blocks WHERE sign_key=?1)",
        params![key_hex],
        |r| r.get(0),
    )
}

/// May `ws` reach Mac `mac` now? `ticked` adds rule 4 (every action but the key check).
fn reachable(c: &Connection, mac: &Mac, ws: &str, ticked: bool) -> rusqlite::Result<bool> {
    if ticked && !mac.ticked.iter().any(|w| w == ws) {
        return Ok(false);
    }
    Ok(reach_before_tick(c, &mac.person)?.iter().any(|w| w == ws))
}

// ---------- signed Mac calls ----------

/// The bytes a Mac signs for one call (design note §1.3).
pub fn call_text(origin: &str, method: &str, path_q: &str, body: &[u8], t: i64) -> Vec<u8> {
    let mut v = Vec::new();
    for (i, part) in [
        "orch-mac-req".as_bytes(),
        origin.as_bytes(),
        method.as_bytes(),
        path_q.as_bytes(),
        sha256_hex(body).as_bytes(),
        t.to_string().as_bytes(),
    ]
    .iter()
    .enumerate()
    {
        if i > 0 {
            v.push(0);
        }
        v.extend_from_slice(part);
    }
    v
}

/// `t=<unix seconds>,sig=<base64url of 64 bytes>`.
fn parse_sig_header(h: &HeaderMap) -> Option<(i64, Vec<u8>)> {
    let s = h.get("x-orch-mac-sig")?.to_str().ok()?;
    let (t, sig) = s.split_once(',')?;
    let t: i64 = t.strip_prefix("t=")?.parse().ok()?;
    let sig = msgsig::b64url_decode_strict(sig.strip_prefix("sig=")?)?;
    (sig.len() == macsig::SIG_LEN).then_some((t, sig))
}

fn computer_token(c: &Connection, h: &HeaderMap) -> Res<String> {
    let (Some(id), Some(tok)) = (
        h.get("x-orch-computer").and_then(|v| v.to_str().ok()),
        auth::bearer(h),
    ) else {
        return Err(unauthorized());
    };
    let hash: Option<Option<String>> = c
        .query_row(
            "SELECT token_hash FROM phones WHERE id=?1 AND kind='computer'",
            [id],
            |r| r.get(0),
        )
        .optional()?;
    match hash.flatten() {
        Some(hh) if ct_eq(&hh, &token_hash(tok)) => Ok(id.to_string()),
        _ => Err(unauthorized()),
    }
}

/// The `X-Orch-Mac-Sig` of a call: fresh, by this sign key, over exactly this call, and taken once.
pub(crate) fn signed_call(
    app: &AppState,
    c: &Connection,
    h: &HeaderMap,
    method: &Method,
    uri: &Uri,
    body: &[u8],
    sign_key: &[u8],
) -> Res<()> {
    let Some((t, sig)) = parse_sig_header(h) else {
        return Err(bad_proof("Every call of a Mac carries X-Orch-Mac-Sig."));
    };
    if (now() - t).abs() > SIG_SKEW {
        return Err(bad_proof(
            "The call's time is too far from the relay's clock. Check the Mac's clock.",
        ));
    }
    let path_q = uri
        .path_and_query()
        .map(|p| p.as_str())
        .unwrap_or(uri.path());
    let text = call_text(
        app.cfg.public_url.trim_end_matches('/'),
        method.as_str(),
        path_q,
        body,
        t,
    );
    if !macsig::verify_raw(sign_key, &text, &sig) {
        return Err(bad_proof("The call's signature does not match."));
    }
    let n = c.execute(
        "INSERT OR IGNORE INTO mac_sigs(hash, at) VALUES(?1, ?2)",
        params![sha256_hex(&sig), now()],
    )?;
    if n != 1 {
        return Err(err(
            StatusCode::CONFLICT,
            "replayed",
            "This call was already made once.",
        ));
    }
    Ok(())
}

/// A Mac call: token, the Mac still signed in for its person, and a fresh signature by its sign key over the call.
fn computer_auth(
    app: &AppState,
    c: &Connection,
    h: &HeaderMap,
    method: &Method,
    uri: &Uri,
    body: &[u8],
) -> Res<Mac> {
    let id = computer_token(c, h)?;
    let Some(mac) = mac_row(c, &id)? else {
        return Err(unauthorized());
    };
    signed_call(app, c, h, method, uri, body, &mac.sign_key)?;
    crate::idle::note_contact(c, "phones", &mac.id);
    c.execute(
        "UPDATE phones SET last_seen=?2, idle_warned_at=NULL, orch_version=COALESCE(?3, orch_version) WHERE id=?1",
        params![mac.id, now(), auth::client_version(h)],
    )?;
    Ok(mac)
}

// ---------- routes ----------

pub fn router() -> Router<AppState> {
    Router::new()
        // the Mac
        .route("/v1/computer/signin", post(signin_start))
        .route("/v1/computer/token", post(signin_token))
        .route("/v1/computer/seal-key", put(mac_seal_key))
        .route("/v1/computer/places", get(places))
        .route("/v1/computer/workspaces", put(tick))
        .route("/v1/computer/live", get(live))
        .route("/v1/computer/ack", post(mac_ack))
        .route("/v1/computer/results", post(mac_send))
        .route("/v1/computer/signout", post(mac_signout))
        .route(
            "/v1/computer/blobs",
            post(mac_upload).layer(axum::extract::DefaultBodyLimit::disable()),
        )
        .route("/v1/computer/blobs/:id", get(mac_download))
        // the workspace
        .route("/v1/mac/on", put(ws_on))
        .route("/v1/mac/seal-key", put(ws_seal_key))
        .route("/v1/mac/devices", get(devices))
        .route("/v1/mac/requests", post(ws_request))
        .route("/v1/mac/results", get(ws_results))
        .route("/v1/mac/results/ack", post(ws_results_ack))
        .route(
            "/v1/mac/blobs",
            post(ws_upload).layer(axum::extract::DefaultBodyLimit::disable()),
        )
        .route("/v1/mac/blobs/:id", get(ws_download))
}

pub fn admin_router() -> Router<AppState> {
    Router::new()
        .route("/admin/api/workspaces/:id/mac", put(admin_switch))
        .route("/admin/api/computers/:id/signout", post(admin_signout))
        .route("/admin/api/computers/:id/block", post(admin_block))
        .route(
            "/admin/api/people/:id/mac-blocks/:key",
            axum::routing::delete(admin_unblock),
        )
        .route("/admin/api/mac-blocks", get(admin_left_blocks))
        .route("/admin/api/mac-limits", get(admin_limits).put(put_limits))
}

// ---------- sign-in ----------

fn token_chars(v: &Value, min: usize, max: usize) -> Option<String> {
    let s = v.as_str()?;
    (s.len() >= min
        && s.len() <= max
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_'))
    .then(|| s.to_string())
}

/// The device's name as the person sees it: plain printable text, 1 to 60 characters.
pub(crate) fn device_name(v: &Value) -> Option<String> {
    let s = v.as_str()?.trim();
    let ok = !s.is_empty()
        && s.chars().count() <= 60
        && s.chars().all(|ch| !ch.is_control())
        && !s.chars().any(|ch| {
            matches!(ch, '\u{200B}'..='\u{200F}' | '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}')
        });
    ok.then(|| s.to_string())
}

pub fn signin_text(origin: &str, challenge: &str, state: &str) -> Vec<u8> {
    let mut v = b"orch-mac-signin".to_vec();
    for p in [origin, challenge, state] {
        v.push(0);
        v.extend_from_slice(p.as_bytes());
    }
    v
}

/// `POST /v1/computer/signin` (no auth) `{code_challenge, code_challenge_method, state, name, sign_key, proof}`
/// -> `201 {flow, url, expires}`. The proof shows the caller holds the sign key; 10 starts an hour per address.
async fn signin_start(
    State(app): State<AppState>,
    peer: Option<ConnectInfo<SocketAddr>>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let v = parse_body(&body)?;
    let state = token_chars(&v["state"], 22, 128)
        .ok_or_else(|| invalid("`state` must be 22 to 128 of A-Z, a-z, 0-9, - and _."))?;
    let challenge = token_chars(&v["code_challenge"], 43, 43)
        .ok_or_else(|| invalid("`code_challenge` must be 43 base64url characters."))?;
    if v["code_challenge_method"] != "S256" {
        return Err(invalid("`code_challenge_method` must be S256."));
    }
    let name = device_name(&v["name"])
        .ok_or_else(|| invalid("`name` must be 1 to 60 printable characters."))?;
    let key = v["sign_key"]
        .as_str()
        .and_then(msgsig::b64url_decode_strict)
        .filter(|k| macsig::public_key_ok(k))
        .ok_or_else(|| {
            invalid("`sign_key` must be a compressed P-256 key (33 bytes, base64url).")
        })?;
    let proof = v["proof"]
        .as_str()
        .and_then(msgsig::b64url_decode_strict)
        .ok_or_else(|| invalid("`proof` must be a signature (64 bytes, base64url)."))?;
    let origin = app.cfg.public_url.trim_end_matches('/').to_string();
    if !macsig::verify_raw(&key, &signin_text(&origin, &challenge, &state), &proof) {
        return Err(bad_proof("The proof does not match the sign key."));
    }
    let addr = crate::signin_pages::client_addr(peer.map(|p| p.0), &h);
    let k = format!("macsignin:{}", crate::signin::addr_key(&addr));
    let c = app.db.lock().unwrap();
    let t = now();
    crate::signin::purge(&c, t);
    if crate::signin::failures(&c, &k, 3600) >= SIGNINS_PER_HOUR {
        return Err(limited(
            "Too many sign-ins started from here. Try again in an hour.",
        ));
    }
    crate::signin::fail(&c, &k);
    crate::signin::make_room(&c, MAC_FLOW, FLOWS_OPEN, t)?;
    c.execute(
        "DELETE FROM computer_flows WHERE flow NOT IN (SELECT id FROM signin_flows)",
        [],
    )?;
    let id = rand_id("sf_", 24);
    c.execute(
        "INSERT INTO signin_flows(id,workspace,state,nonce,challenge,return_to,created_at,expires_at,site)
         VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9)",
        params![id, MAC_FLOW, state, rand_token("", 24), challenge, CALLBACK, t, t + crate::signin::FLOW_SECS,
            addr_site(&addr)],
    )?;
    c.execute(
        "INSERT INTO computer_flows(flow,name,sign_key,created_at) VALUES(?1,?2,?3,?4)",
        params![id, name, hex::encode(&key), t],
    )?;
    Ok((
        StatusCode::CREATED,
        Json(json!({"flow": id, "url": format!("{origin}/signin/{id}"),
            "expires": fmt_time(t + crate::signin::FLOW_SECS)})),
    ))
}

/// `POST /v1/computer/token` (no auth) `{code, code_verifier}` -> `{device, token, person: {id, name}}`. The only
/// route that registers a Mac's sign key. Signing in again with a known key keeps the device's id.
async fn signin_token(State(app): State<AppState>, body: Bytes) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let (Some(code), Some(verifier)) = (v["code"].as_str(), v["code_verifier"].as_str()) else {
        return Err(invalid_grant());
    };
    let c = app.db.lock().unwrap();
    // spent on the first try, whatever goes wrong after
    let row: Option<(String, String, String, String, i64, String)> = c
        .query_row(
            "DELETE FROM signin_codes WHERE hash=?1 RETURNING flow,workspace,person,challenge,expires_at,amr",
            [token_hash(code)],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?)),
        )
        .optional()?;
    let Some((flow, ws, person, challenge, exp, amr)) = row else {
        return Err(invalid_grant());
    };
    let typed_code = serde_json::from_str::<Vec<String>>(&amr)
        .unwrap_or_default()
        .iter()
        .any(|a| a == "otp");
    if ws != MAC_FLOW
        || exp <= now()
        || !crate::signin::pkce_ok(verifier, &challenge)
        || !typed_code
    {
        return Err(invalid_grant());
    }
    let Some((name, key)) = c
        .query_row(
            "DELETE FROM computer_flows WHERE flow=?1 RETURNING name, sign_key",
            [&flow],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
        )
        .optional()?
    else {
        return Err(invalid_grant());
    };
    let Some((pname, gen)) = c
        .query_row("SELECT name, gen FROM people WHERE id=?1", [&person], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?))
        })
        .optional()?
    else {
        return Err(invalid_grant());
    };
    if !crate::webapp::devices_on(&c, &person)? {
        return Err(forbidden_code(
            "devices_off",
            "Phones and browsers are off for you. Ask your relay admin.",
        ));
    }
    if blocked(&c, &person, &key)? {
        return Err(forbidden_code(
            "blocked",
            "Your relay admin blocked this Mac. Ask them.",
        ));
    }
    let t = now();
    let token = rand_token("mc_", 32);
    let known: Option<(String, String)> = c
        .query_row(
            "SELECT m.id, m.person FROM computers m JOIN phones p ON p.id=m.id WHERE m.sign_key=?1",
            [&key],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let tx = c.unchecked_transaction()?;
    let known = match known {
        Some((old, other)) if other != person => {
            if mac_row(&c, &old)?.is_some() {
                return Err(err(
                    StatusCode::CONFLICT,
                    "other_person",
                    "This Mac is signed in for another person. Sign that person out on the Mac first.",
                ));
            }
            // signed out: the other person's device goes, this person gets a new one with a new id, so no tick
            // and no key check of the other person counts for it
            crate::idle::remove_phone(&c, &old)?;
            None
        }
        k => k,
    };
    let id = match known {
        Some((id, _)) => {
            c.execute(
                "UPDATE phones SET token_hash=?2, name=?3, last_seen=?4, paired_at=?4, idle_warned_at=NULL WHERE id=?1",
                params![id, token_hash(&token), name, t],
            )?;
            c.execute(
                "UPDATE computers SET gen=?2, signed_in_at=?3 WHERE id=?1",
                params![id, gen, t],
            )?;
            id
        }
        None => {
            // a Mac removed earlier leaves its keys behind: they go now
            c.execute("DELETE FROM computers WHERE sign_key=?1", [&key])?;
            let id = rand_id("ph_", 10);
            c.execute(
                "INSERT INTO phones(id,name,workspaces,token_hash,created_at,last_seen,paired_at,kind,person_id)
                 VALUES(?1,?2,'[]',?3,?4,?4,?4,'computer',?5)",
                params![id, name, token_hash(&token), t, person],
            )?;
            c.execute(
                "INSERT INTO computers(id,person,gen,sign_key,created_at,signed_in_at) VALUES(?1,?2,?3,?4,?5,?5)",
                params![id, person, gen, key, t],
            )?;
            id
        }
    };
    crate::webapp::history(
        &c,
        "mac_signin",
        &pname,
        &format!("{pname} signed in a Mac: {name}"),
    );
    tx.commit()?;
    Ok(Json(
        json!({"device": id, "token": token, "person": {"id": person, "name": pname}}),
    ))
}

/// A signed seal-key statement: the exact keys, a 65-byte seal key, `created_ms` > 0. `who` is `("device", ph_…)`
/// or `("ws", ws_…)`. Returns the statement and its created_ms.
pub(crate) fn read_statement(
    signed: &[u8],
    who: (&str, &str),
) -> Result<(Map<String, Value>, i64), ApiError> {
    let m = msgsig::read_strict_json(signed)
        .map_err(|_| sig_refused(SigError::BadJson("statement")))?;
    let want: &[&str] = if who.0 == "ws" {
        &["v", "ws", "name", "seal", "created_ms"]
    } else {
        &["v", "device", "seal", "created_ms"]
    };
    let bad = |f: &'static str| sig_refused(SigError::BadField(f));
    if m.len() != want.len() || !want.iter().all(|k| m.contains_key(*k)) {
        return Err(bad("fields"));
    }
    if m["v"].as_i64() != Some(1) {
        return Err(bad("v"));
    }
    if m[who.0].as_str() != Some(who.1) {
        return Err(sig_refused(SigError::WrongSender));
    }
    if who.0 == "ws" {
        let ok = m["name"].as_str().is_some_and(|n| {
            !n.is_empty() && n.chars().count() <= 80 && !n.chars().any(char::is_control)
        });
        if !ok {
            return Err(bad("name"));
        }
    }
    let seal_ok = m["seal"]
        .as_str()
        .and_then(msgsig::b64url_decode_strict)
        .is_some_and(|k| macsig::seal_key_ok(&k));
    if !seal_ok {
        return Err(bad("seal"));
    }
    let ms = m["created_ms"]
        .as_i64()
        // never far ahead of the relay's clock, or a later statement could never replace it
        .filter(|n| *n > 0 && *n <= now() * 1000 + 300_000)
        .ok_or_else(|| bad("created_ms"))?;
    Ok((m, ms))
}

/// A Mac's seal-key statement as the relay takes it: sig_v 2 by `sign_key`, purpose `seal-key`, the fields right
/// and `device` = this Mac (shared vectors `seal_statements`).
pub fn mac_statement_ok(env: &Value, sign_key: &[u8], device: &str) -> bool {
    macsig::verify(env, "seal-key", sign_key)
        .ok()
        .is_some_and(|signed| read_statement(&signed, ("device", device)).is_ok())
}

/// A workspace's seal-key statement: sig_v 1 by its Ed25519 key, purpose `seal-key`, `ws` = this workspace.
pub fn ws_statement_ok(env: &Value, key: &[u8; 32], ws: &str) -> bool {
    let Ok(e) = msgsig::read_envelope(env) else {
        return false;
    };
    msgsig::key_id(key) == e.key_id
        && msgsig::verify_raw(key, &macsig::signature_input("seal-key", &e.signed), &e.sig)
        && read_statement(&e.signed, ("ws", ws)).is_ok()
}

/// Keep a newer statement (`created_ms` higher), take the same bytes again, refuse an older one (no rollback).
pub(crate) fn keep_statement(old: Option<(String, i64)>, env: &Value, ms: i64) -> Res<bool> {
    match old {
        Some((o, oms))
            if oms > ms
                || (oms == ms && serde_json::from_str::<Value>(&o).ok().as_ref() != Some(env)) =>
        {
            Err(err(
                StatusCode::CONFLICT,
                "stale",
                "A newer seal key is already stored.",
            ))
        }
        Some((_, oms)) if oms == ms => Ok(false),
        _ => Ok(true),
    }
}

/// `PUT /v1/computer/seal-key` `{envelope}`: the Mac's seal key, certified by its sign key (sig_v 2, purpose
/// `seal-key`, `{"v":1,"device":"ph_…","seal":"…","created_ms":…}`). 201 stored, 200 the same again.
async fn mac_seal_key(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    body: Bytes,
) -> Res<StatusCode> {
    let c = app.db.lock().unwrap();
    let mac = computer_auth(&app, &c, &h, &method, &uri, &body)?;
    let v = parse_body(&body)?;
    let env = &v["envelope"];
    let signed = macsig::verify(env, "seal-key", &mac.sign_key).map_err(sig_refused)?;
    let (_, ms) = read_statement(&signed, ("device", &mac.id))?;
    let old: Option<(Option<String>, Option<i64>)> = c
        .query_row(
            "SELECT seal, seal_ms FROM computers WHERE id=?1",
            [&mac.id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let old = old.and_then(|(s, m)| Some((s?, m?)));
    if !keep_statement(old, env, ms)? {
        return Ok(StatusCode::OK);
    }
    c.execute(
        "UPDATE computers SET seal=?2, seal_ms=?3 WHERE id=?1",
        params![mac.id, env.to_string(), ms],
    )?;
    app.notify.notify_waiters();
    Ok(StatusCode::CREATED)
}

fn seal_of_ws(c: &Connection, ws: &str) -> Value {
    c.query_row("SELECT mac_seal FROM workspaces WHERE id=?1", [ws], |r| {
        r.get::<_, Option<String>>(0)
    })
    .ok()
    .flatten()
    .and_then(|s| serde_json::from_str(&s).ok())
    .unwrap_or(Value::Null)
}

fn places_json(c: &Connection, mac: &Mac) -> rusqlite::Result<Value> {
    let mut items = vec![];
    for ws in reach_before_tick(c, &mac.person)? {
        let (name, last): (String, Option<i64>) = c.query_row(
            "SELECT name, last_seen FROM workspaces WHERE id=?1",
            [&ws],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        items.push(
            json!({"id": ws, "name": name, "online": store::online(last),
            "ticked": mac.ticked.contains(&ws), "sign_key": crate::signkeys::info(c, &ws),
            "seal": seal_of_ws(c, &ws)}),
        );
    }
    Ok(json!({ "items": items }))
}

/// `GET /v1/computer/places`: the workspaces that pass reach rules 1-3, with online state, the workspace's sign key
/// and its signed seal-key statement (the Mac checks both; the relay's word is never enough).
async fn places(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let mac = computer_auth(&app, &c, &h, &method, &uri, b"")?;
    Ok(Json(places_json(&c, &mac)?))
}

/// `PUT /v1/computer/workspaces` `{items: ["ws_…"]}`: the workspaces the person ticked (each must pass rules 1-3).
async fn tick(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    body: Bytes,
) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let mac = computer_auth(&app, &c, &h, &method, &uri, &body)?;
    let v = parse_body(&body)?;
    let Some(list) = v["items"].as_array().filter(|a| a.len() <= 50) else {
        return Err(invalid(
            "`items` must be a list of at most 50 workspace ids.",
        ));
    };
    let reach = reach_before_tick(&c, &mac.person)?;
    let mut items: Vec<String> = vec![];
    for w in list {
        let Some(w) = w.as_str() else {
            return Err(invalid("Each item is a workspace id."));
        };
        if !reach.iter().any(|r| r == w) {
            return Err(not_reachable());
        }
        if !items.iter().any(|i| i == w) {
            items.push(w.to_string());
        }
    }
    c.execute(
        "UPDATE computers SET ticked=?2 WHERE id=?1",
        params![mac.id, serde_json::to_string(&items).unwrap()],
    )?;
    app.notify.notify_waiters();
    Ok(Json(json!({ "items": items })))
}

/// `POST /v1/computer/signout`: the Mac signs itself out (its token ends; its keys stay for a sign-in again).
async fn mac_signout(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    body: Bytes,
) -> Res<StatusCode> {
    let c = app.db.lock().unwrap();
    let mac = computer_auth(&app, &c, &h, &method, &uri, &body)?;
    end_mac(&c, &mac.id)?;
    crate::webapp::history(
        &c,
        "mac_signout",
        &mac.name,
        &format!("{} signed out", mac.name),
    );
    drop(c);
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

/// End a Mac's token and every request still waiting for it (each gets `not_delivered`).
pub fn end_mac(c: &Connection, id: &str) -> rusqlite::Result<()> {
    c.execute(
        "UPDATE phones SET token_hash=NULL WHERE id=?1 AND kind='computer'",
        [id],
    )?;
    let open: Vec<(String, String)> = c
        .prepare(
            "SELECT id, from_addr FROM mac_msgs WHERE kind='req' AND to_addr=?1 AND taken_at IS NULL AND status IS NULL",
        )?
        .query_map([id], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<Result<_, _>>()?;
    for (rid, ws) in open {
        not_delivered(c, &rid, id, &ws)?;
    }
    Ok(())
}

// ---------- the workspace side ----------

/// `PUT /v1/mac/on` `{on}`: the workspace turns This Mac on or off for itself (Personal; off by default).
async fn ws_on(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let Some(on) = v["on"].as_bool() else {
        return Err(invalid("`on` must be true or false."));
    };
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    c.execute(
        "UPDATE workspaces SET mac_ws_on=?2, mac_ws_at=?3 WHERE id=?1",
        params![ws, on as i64, now()],
    )?;
    let name = store::ws_name(&c, &ws).unwrap_or_default();
    crate::webapp::history(
        &c,
        "mac_workspace",
        &name,
        &format!("{name} turned This Mac {}", if on { "on" } else { "off" }),
    );
    drop(c);
    app.notify.notify_waiters();
    let c = app.db.lock().unwrap();
    Ok(Json(switch_json(&c, &ws)))
}

pub fn switch_json(c: &Connection, ws: &str) -> Value {
    c.query_row(
        "SELECT mac_on, mac_by, mac_at, mac_ws_on, mac_ws_at FROM workspaces WHERE id=?1",
        [ws],
        |r| {
            let at: Option<i64> = r.get(2)?;
            let wat: Option<i64> = r.get(4)?;
            Ok(
                json!({"on": r.get::<_, i64>(0)? == 1, "by": r.get::<_, Option<String>>(1)?,
                "at": at.map(fmt_time), "workspace_on": r.get::<_, i64>(3)? == 1,
                "workspace_at": wat.map(fmt_time)}),
            )
        },
    )
    .unwrap_or(json!({"on": false, "workspace_on": false}))
}

/// `PUT /v1/mac/seal-key` `{envelope}`: the workspace's seal key, signed with its Ed25519 key (sig_v 1, purpose
/// `seal-key`, `{"v":1,"ws":"ws_…","name":"…","seal":"…","created_ms":…}`), replaced every day by the workspace.
async fn ws_seal_key(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<StatusCode> {
    let v = parse_body(&body)?;
    let env = v["envelope"].clone();
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    let key = crate::signgate::usable_key(&c, &ws)?;
    let e = msgsig::read_envelope(&env).map_err(sig_refused)?;
    if msgsig::key_id(&key) != e.key_id {
        return Err(sig_refused(SigError::UnknownKey));
    }
    if !msgsig::verify_raw(
        &key,
        &macsig::signature_input("seal-key", &e.signed),
        &e.sig,
    ) {
        return Err(sig_refused(SigError::BadSignature));
    }
    let (_, ms) = read_statement(&e.signed, ("ws", &ws))?;
    let old: Option<(Option<String>, Option<i64>)> = c
        .query_row(
            "SELECT mac_seal, mac_seal_ms FROM workspaces WHERE id=?1",
            [&ws],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let old = old.and_then(|(s, m)| Some((s?, m?)));
    if !keep_statement(old, &env, ms)? {
        return Ok(StatusCode::OK);
    }
    c.execute(
        "UPDATE workspaces SET mac_seal=?2, mac_seal_ms=?3 WHERE id=?1",
        params![ws, env.to_string(), ms],
    )?;
    drop(c);
    app.notify.notify_waiters();
    Ok(StatusCode::CREATED)
}

fn mac_online(app: &AppState, id: &str) -> bool {
    app.feed_streams
        .lock()
        .unwrap()
        .get(&mac_stream_key(id))
        .is_some_and(|n| *n > 0)
}

fn mac_stream_key(id: &str) -> String {
    format!("mac:{id}")
}

/// `GET /v1/mac/devices`: the switch state and the Macs that may reach this workspace now (rules 1-3; `ticked`
/// says rule 4), each with its sign key and its signed seal-key statement.
async fn devices(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    let ids: Vec<String> = c
        .prepare(
            "SELECT m.id FROM computers m JOIN phones p ON p.id=m.id JOIN person_rights r ON r.person=m.person
             WHERE r.workspace=?1 AND r.access='owner' AND p.token_hash IS NOT NULL ORDER BY p.name, m.id",
        )?
        .query_map([&ws], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    let mut items = vec![];
    for id in ids {
        let Some(mac) = mac_row(&c, &id)? else {
            continue;
        };
        if !reachable(&c, &mac, &ws, false)? {
            continue;
        }
        let (last, pname, seal): (Option<i64>, String, Option<String>) = c.query_row(
            "SELECT p.last_seen, pe.name, m.seal FROM phones p JOIN computers m ON m.id=p.id
             JOIN people pe ON pe.id=m.person WHERE p.id=?1",
            [&id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )?;
        items.push(json!({"id": id, "name": mac.name, "kind": "computer",
            "person": {"id": mac.person, "name": pname},
            "online": mac_online(&app, &id), "last_seen": last.map(fmt_time),
            "ticked": mac.ticked.contains(&ws),
            "sign_key": {"alg": "p256", "public_key": B64URL.encode(&mac.sign_key),
                "key_id": macsig::key_id(&mac.sign_key)},
            "seal": seal.and_then(|s| serde_json::from_str::<Value>(&s).ok()).unwrap_or(Value::Null)}));
    }
    let mut out = switch_json(&c, &ws);
    out["items"] = Value::Array(items);
    Ok(Json(out))
}

/// `mq_` / `ma_` / `mk_` / `kr_` + 26 Crockford base32 characters (128 random bits in the first 26 × 5 bits).
pub fn valid_mid(s: &str, prefix: &str) -> bool {
    s.len() == prefix.len() + 26
        && s.starts_with(prefix)
        && s[prefix.len()..]
            .bytes()
            .all(|b| b"0123456789ABCDEFGHJKMNPQRSTVWXYZ".contains(&b))
}

/// The `sealed` part: `{"inline": "<base64url>"}` or `{"blob_id", "size", "sha256"}`. Inline bytes are checked here;
/// a file is checked against the stored upload by the caller.
pub(crate) enum Sealed {
    Inline(usize),
    Blob(String, i64, String),
}

pub(crate) fn read_sealed(v: &Value) -> Result<Sealed, ApiError> {
    let bad = || sig_refused(SigError::BadField("sealed"));
    let o = v.as_object().ok_or_else(bad)?;
    if o.len() == 1 {
        let raw = o
            .get("inline")
            .and_then(Value::as_str)
            .filter(|s| s.len() <= (MAX_PLAIN_INLINE + SEAL_OVERHEAD + 4) * 4 / 3 + 4)
            .and_then(msgsig::b64url_decode_strict)
            .ok_or_else(bad)?;
        if raw.len() < SEAL_OVERHEAD + 4
            || raw.len() > MAX_PLAIN_INLINE + SEAL_OVERHEAD + 4
            || &raw[..4] != MAGIC
        {
            return Err(bad());
        }
        return Ok(Sealed::Inline(raw.len()));
    }
    if o.len() != 3 {
        return Err(bad());
    }
    let id = o
        .get("blob_id")
        .and_then(Value::as_str)
        .filter(|s| valid_id(s, "b_", 16))
        .ok_or_else(bad)?;
    let size = o
        .get("size")
        .and_then(Value::as_i64)
        .filter(|n| *n > 0 && *n as usize <= MAX_PLAIN_FILE + SEAL_OVERHEAD + 4)
        .ok_or_else(bad)?;
    let sha = o
        .get("sha256")
        .and_then(Value::as_str)
        .filter(|s| {
            s.len() == 64
                && s.bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        })
        .ok_or_else(bad)?;
    Ok(Sealed::Blob(id.to_string(), size, sha.to_string()))
}

/// A file named in a message: uploaded by the sender, same size and hash, not named by another message yet.
pub(crate) fn claim_blob(
    c: &Connection,
    s: &Sealed,
    sender: &str,
    msg_id: &str,
) -> Res<Option<String>> {
    let Sealed::Blob(id, size, sha) = s else {
        return Ok(None);
    };
    let row: Option<(String, i64, String, Option<String>)> = c
        .query_row(
            "SELECT uploader, size, sha256, named_by FROM mac_blobs WHERE id=?1",
            [id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
        )
        .optional()?;
    match row {
        Some((up, sz, h, named))
            if up == sender
                && sz == *size
                && h == *sha
                && named.as_deref().is_none_or(|n| n == msg_id) =>
        {
            c.execute(
                "UPDATE mac_blobs SET named_by=?2 WHERE id=?1",
                params![id, msg_id],
            )?;
            Ok(Some(id.clone()))
        }
        _ => Err(err(
            StatusCode::UNPROCESSABLE_ENTITY,
            "signed_mismatch",
            "The message names a file that was not uploaded by its sender with this size and hash.",
        )),
    }
}

/// Count one request against the limits, or say how long to wait.
pub(crate) fn count_request(c: &Connection, ws: &str, mac: &str) -> MRes<()> {
    let l = limits(c);
    let t = now();
    let window = |sql: &str, p: &[&dyn rusqlite::ToSql]| -> rusqlite::Result<(i64, Option<i64>)> {
        c.query_row(sql, p, |r| Ok((r.get(0)?, r.get(1)?)))
    };
    let (n, first) = window(
        "SELECT COALESCE(SUM(n),0), MIN(at) FROM mac_counts WHERE kind='req' AND ws=?1 AND mac=?2 AND at>?3",
        &[&ws, &mac, &(t - 60)],
    )?;
    if n >= l.pair_per_minute {
        return Err(MacErr::Limited(
            first.map_or(60, |f| f + 60 - t),
            "Too many requests to this Mac.",
        ));
    }
    let (n, first) = window(
        "SELECT COALESCE(SUM(n),0), MIN(at) FROM mac_counts WHERE kind='req' AND ws=?1 AND mac=?2 AND at>?3",
        &[&ws, &mac, &(t - 86_400)],
    )?;
    if n >= l.pair_per_day {
        return Err(MacErr::Limited(
            first.map_or(86_400, |f| f + 86_400 - t),
            "This workspace sent its requests for today to this Mac.",
        ));
    }
    let (n, first) = window(
        "SELECT COALESCE(SUM(n),0), MIN(at) FROM mac_counts WHERE kind='req' AND mac=?1 AND at>?2",
        &[&mac, &(t - 86_400)],
    )?;
    if n >= l.mac_per_day {
        return Err(MacErr::Limited(
            first.map_or(86_400, |f| f + 86_400 - t),
            "This Mac took all its requests for today.",
        ));
    }
    c.execute(
        "INSERT INTO mac_counts(at,kind,ws,mac,n) VALUES(?1,'req',?2,?3,1)",
        params![t, ws, mac],
    )?;
    Ok(())
}

/// A step or read inside a session: its own bucket per pair (a minute and a day).
fn count_session(c: &Connection, ws: &str, mac: &str) -> MRes<()> {
    let l = limits(c);
    let t = now();
    for (span, max, why) in [
        (60, l.ctl_per_minute, "Too many steps to this Mac."),
        (
            86_400,
            l.ctl_per_day,
            "This workspace sent its steps for today to this Mac.",
        ),
    ] {
        let (n, first): (i64, Option<i64>) = c.query_row(
            "SELECT COALESCE(SUM(n),0), MIN(at) FROM mac_counts WHERE kind='ctl' AND ws=?1 AND mac=?2 AND at>?3",
            params![ws, mac, t - span],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        if n >= max {
            return Err(MacErr::Limited(first.map_or(span, |f| f + span - t), why));
        }
    }
    // the Mac as a whole (all workspaces together): twice a pair's minute and day; the Mac itself runs steps only
    // inside its one running session, so more is only work for it (each request is opened and written down)
    for (span, max, why) in [
        (
            60,
            l.ctl_per_minute.saturating_mul(2),
            "This Mac takes no more steps this minute.",
        ),
        (
            86_400,
            l.ctl_per_day.saturating_mul(2),
            "This Mac took all its steps for today.",
        ),
    ] {
        let (n, first): (i64, Option<i64>) = c.query_row(
            "SELECT COALESCE(SUM(n),0), MIN(at) FROM mac_counts WHERE kind='ctl' AND mac=?1 AND at>?2",
            params![mac, t - span],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        if n >= max {
            return Err(MacErr::Limited(first.map_or(span, |f| f + span - t), why));
        }
    }
    c.execute(
        "INSERT INTO mac_counts(at,kind,ws,mac,n) VALUES(?1,'ctl',?2,?3,1)",
        params![t, ws, mac],
    )?;
    Ok(())
}

/// The key check and cancel are outside the request limits, but have their own small one per pair and direction.
pub const FREE_PER_MINUTE: i64 = 20;

pub(crate) fn count_free(c: &Connection, ws: &str, mac: &str) -> MRes<()> {
    let t = now();
    let (n, first): (i64, Option<i64>) = c.query_row(
        "SELECT COALESCE(SUM(n),0), MIN(at) FROM mac_counts WHERE kind='free' AND ws=?1 AND mac=?2 AND at>?3",
        params![ws, mac, t - 60],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    if n >= FREE_PER_MINUTE {
        return Err(MacErr::Limited(
            first.map_or(60, |f| f + 60 - t),
            "Too many key check steps.",
        ));
    }
    c.execute(
        "INSERT INTO mac_counts(at,kind,ws,mac,n) VALUES(?1,'free',?2,?3,1)",
        params![t, ws, mac],
    )?;
    Ok(())
}

/// Steps of one computer to one workspace that nobody took yet. A real check has two, five times an hour at most.
const STEPS_WAITING: i64 = 20;
/// A step has a few short fields; blanks around them would be stored too.
const STEP_BYTES: usize = 1024;

/// Room for a step of the key check from a computer. It answers no request, so without this one computer could
/// fill the disk for everybody. Counted apart from the workspace's own steps, so it cannot use those up.
pub(crate) fn step_room(
    c: &Connection,
    kind: &str,
    from: &str,
    ws: &str,
    signed: &[u8],
) -> Result<(), ApiError> {
    if signed.len() > STEP_BYTES {
        return Err(sig_refused(SigError::BadField("size")));
    }
    let t = now();
    let waiting: i64 = c.query_row(
        "SELECT COUNT(*) FROM mac_msgs WHERE to_addr=?1 AND kind=?2 AND from_addr=?3",
        params![ws, kind, from],
        |r| r.get(0),
    )?;
    let minute: i64 = c.query_row(
        "SELECT COALESCE(SUM(n),0) FROM mac_counts WHERE kind='step' AND ws=?1 AND mac=?2 AND at>?3",
        params![ws, from, t - 60],
        |r| r.get(0),
    )?;
    if waiting >= STEPS_WAITING || minute >= FREE_PER_MINUTE {
        return Err(limited("Too many key check steps."));
    }
    c.execute(
        "INSERT INTO mac_counts(at,kind,ws,mac,n) VALUES(?1,'step',?2,?3,1)",
        params![t, ws, from],
    )?;
    Ok(())
}

pub(crate) fn exact_keys(
    m: &Map<String, Value>,
    required: &[&str],
    optional: &[&str],
) -> Result<(), ApiError> {
    if !required.iter().all(|k| m.contains_key(*k))
        || m.keys()
            .any(|k| !required.contains(&k.as_str()) && !optional.contains(&k.as_str()))
    {
        return Err(sig_refused(SigError::BadField("fields")));
    }
    Ok(())
}

pub(crate) fn int_field(m: &Map<String, Value>, k: &'static str) -> Result<i64, ApiError> {
    m.get(k)
        .and_then(Value::as_i64)
        .filter(|n| *n > 0)
        .ok_or_else(|| sig_refused(SigError::BadField(k)))
}

/// `POST /v1/mac/requests` `{envelope}`: one request from this workspace to one Mac, signed with the workspace's
/// Ed25519 key (purpose `msg`). The relay checks the signature, the fields, reach, the limits and the file; it
/// never opens `sealed`. 201 queued, 200 duplicate (the same bytes again), 409 replayed (other bytes, same id).
async fn ws_request(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> MRes<(StatusCode, Json<Value>)> {
    let v = parse_body(&body)?;
    let env = v["envelope"].clone();
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    sweep_expired(&c)?;
    let key = crate::signgate::usable_key(&c, &ws)?;
    let e = msgsig::read_envelope(&env).map_err(sig_refused)?;
    if msgsig::key_id(&key) != e.key_id {
        return Err(sig_refused(SigError::UnknownKey).into());
    }
    if !msgsig::verify_raw(&key, &msgsig::signature_input("msg", &e.signed), &e.sig) {
        return Err(sig_refused(SigError::BadSignature).into());
    }
    let m = msgsig::read_strict_json(&e.signed)
        .map_err(|_| sig_refused(SigError::BadJson("request")))?;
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
    let bad = |f: &'static str| MacErr::Api(sig_refused(SigError::BadField(f)));
    if m["v"].as_i64() != Some(1) {
        return Err(bad("v"));
    }
    if m["type"] != "mac" {
        return Err(bad("type"));
    }
    let id = m["id"]
        .as_str()
        .filter(|s| valid_mid(s, "mq_"))
        .ok_or_else(|| bad("id"))?;
    if m["from"].as_str() != Some(ws.as_str()) {
        return Err(sig_refused(SigError::WrongSender).into());
    }
    let to = m["to"]
        .as_str()
        .filter(|s| valid_id(s, "ph_", 10))
        .ok_or_else(|| bad("to"))?;
    let action = m["action"]
        .as_str()
        .filter(|a| ACTIONS.contains(a))
        .ok_or_else(|| bad("action"))?;
    let created = int_field(&m, "created_ms")?;
    let expires = int_field(&m, "expires_ms")?;
    if expires <= created || expires > created + REQ_LIFE_MS {
        return Err(bad("expires_ms"));
    }
    let sealed = read_sealed(&m["sealed"])?;
    let digest = sha256_hex(&e.signed);
    // the same id again: the same bytes are a duplicate, other bytes a replay
    let seen: Option<Option<String>> = c
        .query_row("SELECT digest FROM mac_msgs WHERE id=?1", [id], |r| {
            r.get(0)
        })
        .optional()?;
    if let Some(old) = seen {
        if old.as_deref() == Some(digest.as_str()) {
            return Ok((
                StatusCode::OK,
                Json(json!({"id": id, "status": "duplicate"})),
            ));
        }
        return Err(sig_refused(SigError::Replayed).into());
    }
    // the relay's clock bounds the 2 minutes: no request made for later, none that lives longer from now
    let now_ms = now() * 1000;
    if created > now_ms + SIG_SKEW * 1000 || expires > now_ms + REQ_LIFE_MS + SIG_SKEW * 1000 {
        return Err(bad("created_ms"));
    }
    if expires <= now_ms {
        return Err(err(
            StatusCode::UNPROCESSABLE_ENTITY,
            "expired",
            "This request ran out before it reached the relay.",
        )
        .into());
    }
    let Some(mac) = mac_row(&c, to)? else {
        if crate::reach::is_mine(&c, to, &ws)? {
            return Err(crate::reach::wrong_kind().into());
        }
        return Err(not_reachable().into());
    };
    if !reachable(&c, &mac, &ws, action != "mac.check")? {
        return Err(not_reachable().into());
    }
    if !mac.has_seal {
        return Err(err(
            StatusCode::CONFLICT,
            "not_ready",
            "This Mac has not finished signing in. Try again later.",
        )
        .into());
    }
    let tx = c.unchecked_transaction()?;
    if FREE_ACTIONS.contains(&action) {
        count_free(&c, &ws, to)?;
    } else if SESSION_ACTIONS.contains(&action) {
        count_session(&c, &ws, to)?;
    } else {
        count_request(&c, &ws, to)?;
    }
    let blob = claim_blob(&c, &sealed, &ws, id)?;
    let size = match &sealed {
        Sealed::Inline(n) => *n as i64,
        Sealed::Blob(_, n, _) => *n,
    };
    c.execute(
        "INSERT INTO mac_msgs(id,kind,from_addr,to_addr,action,envelope,digest,blob_id,size,created_at,expires_ms)
         VALUES(?1,'req',?2,?3,?4,?5,?6,?7,?8,?9,?10)",
        params![id, ws, to, action, env.to_string(), digest, blob, size, now(), expires],
    )?;
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok((
        StatusCode::CREATED,
        Json(json!({"id": id, "status": "queued"})),
    ))
}

/// A request the Mac did not take in time: the relay's own `not_delivered` (unsigned, only a hint) for the sender.
fn not_delivered(c: &Connection, rid: &str, mac: &str, ws: &str) -> rusqlite::Result<()> {
    let n = c.execute(
        "UPDATE mac_msgs SET status='not_delivered' WHERE id=?1 AND status IS NULL AND taken_at IS NULL",
        [rid],
    )?;
    if n == 1 {
        c.execute(
            "INSERT OR IGNORE INTO mac_msgs(id,kind,from_addr,to_addr,reply_to,status,created_at)
             VALUES(?1,'relay',?2,?3,?4,'not_delivered',?5)",
            params![rand_id("mr_", 20), mac, ws, rid, now()],
        )?;
    }
    Ok(())
}

/// Every request past its 2 minutes and not taken gets `not_delivered`.
pub fn sweep_expired(c: &Connection) -> rusqlite::Result<usize> {
    let due: Vec<(String, String, String)> = c
        .prepare(
            "SELECT id, to_addr, from_addr FROM mac_msgs WHERE kind='req' AND status IS NULL AND taken_at IS NULL
             AND expires_ms<=?1",
        )?
        .query_map([now() * 1000], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
        .collect::<Result<_, _>>()?;
    for (rid, mac, ws) in &due {
        not_delivered(c, rid, mac, ws)?;
    }
    Ok(due.len())
}

fn item_json(row: &MsgRow) -> Value {
    let env: Value = row
        .envelope
        .as_deref()
        .and_then(|s| serde_json::from_str(s).ok())
        .unwrap_or(Value::Null);
    let mut o = json!({"seq": row.seq, "id": row.id, "kind": row.kind, "from": row.from, "to": row.to,
        "envelope": env});
    if let Some(a) = &row.action {
        o["action"] = a.clone().into();
    }
    if let Some(r) = &row.reply_to {
        o["reply_to"] = r.clone().into();
    }
    if let Some(s) = &row.status {
        o["status"] = s.clone().into();
    }
    if let Some(b) = &row.blob {
        o["blob_id"] = b.clone().into();
    }
    if row.kind == "relay" {
        o["relay"] = true.into();
    }
    o
}

struct MsgRow {
    seq: i64,
    id: String,
    kind: String,
    from: String,
    to: String,
    action: Option<String>,
    reply_to: Option<String>,
    status: Option<String>,
    envelope: Option<String>,
    blob: Option<String>,
}

fn msg_rows(
    c: &Connection,
    sql: &str,
    p: &[&dyn rusqlite::ToSql],
) -> rusqlite::Result<Vec<MsgRow>> {
    c.prepare(sql)?
        .query_map(p, |r| {
            Ok(MsgRow {
                seq: r.get(0)?,
                id: r.get(1)?,
                kind: r.get(2)?,
                from: r.get(3)?,
                to: r.get(4)?,
                action: r.get(5)?,
                reply_to: r.get(6)?,
                status: r.get(7)?,
                envelope: r.get(8)?,
                blob: r.get(9)?,
            })
        })?
        .collect()
}

const COLS: &str = "seq,id,kind,from_addr,to_addr,action,reply_to,status,envelope,blob_id";

/// `GET /v1/mac/results?wait=0..30`: what the Macs sent this workspace (signed `mac_result` and `mac_check`) and the
/// relay's `not_delivered` hints, oldest first, until acked. Long-polls up to `wait` seconds when there is none.
async fn ws_results(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    let wait = q
        .get("wait")
        .map(|w| w.parse::<u64>().ok().filter(|n| *n <= 30))
        .unwrap_or(Some(0))
        .ok_or_else(|| invalid("`wait` must be 0 to 30 seconds."))?;
    let ws = {
        let c = app.db.lock().unwrap();
        auth::workspace(&c, &h)?
    };
    let until = tokio::time::Instant::now() + Duration::from_secs(wait);
    loop {
        let notified = app.notify.notified();
        tokio::pin!(notified);
        notified.as_mut().enable();
        let items = {
            let c = app.db.lock().unwrap();
            sweep_expired(&c)?;
            msg_rows(
                &c,
                &format!("SELECT {COLS} FROM mac_msgs WHERE to_addr=?1 AND kind IN ('res','check','relay') ORDER BY seq LIMIT 50"),
                &[&ws],
            )?
        };
        if !items.is_empty() || tokio::time::Instant::now() >= until {
            return Ok(Json(
                json!({"items": items.iter().map(item_json).collect::<Vec<_>>()}),
            ));
        }
        tokio::select! {
            _ = &mut notified => {}
            _ = tokio::time::sleep_until(until) => {}
            // the relay stops: nothing yet, ask again after the restart
            _ = app.stopping() => return Ok(Json(json!({"items": []}))),
            _ = tokio::time::sleep(Duration::from_secs(5)) => {}
        }
    }
}

/// `POST /v1/mac/results/ack` `{ids: [...]}`: the workspace has them (and fetched their files); they and their files
/// go now.
async fn ws_results_ack(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let Some(ids) = v["ids"]
        .as_array()
        .filter(|a| !a.is_empty() && a.len() <= 100)
    else {
        return Err(invalid("`ids` must be a list of 1 to 100 message ids."));
    };
    let (n, gone) = {
        let c = app.db.lock().unwrap();
        let ws = auth::workspace(&c, &h)?;
        let mut n = 0;
        for id in ids.iter().filter_map(Value::as_str) {
            n += c.execute(
                "DELETE FROM mac_msgs WHERE id=?1 AND to_addr=?2 AND kind IN ('res','check','relay')",
                params![id, ws],
            )?;
        }
        (n, purge(&c, now()))
    };
    delete_files(&app, gone).await;
    Ok(Json(json!({ "acked": n })))
}

// ---------- the Mac's stream, ack and answers ----------

struct StreamSlot {
    app: AppState,
    key: String,
}

impl Drop for StreamSlot {
    fn drop(&mut self) {
        let mut m = self.app.feed_streams.lock().unwrap();
        if let Some(n) = m.get_mut(&self.key) {
            *n = n.saturating_sub(1);
            if *n == 0 {
                m.remove(&self.key);
            }
        }
    }
}

/// The requests waiting for this Mac after `cursor`: still in their 2 minutes, from a workspace that still
/// reaches it (ticked; the key check only needs rules 1-3).
fn pending(c: &Connection, mac: &Mac, cursor: i64) -> rusqlite::Result<Vec<MsgRow>> {
    // the reach filter is part of the query, so requests of a workspace that lost its reach never hold up others
    let reach = reach_before_tick(c, &mac.person)?;
    let ticked: Vec<&String> = reach.iter().filter(|w| mac.ticked.contains(w)).collect();
    msg_rows(
        c,
        &format!(
            "SELECT {COLS} FROM mac_msgs WHERE to_addr=?1 AND kind='req' AND status IS NULL AND taken_at IS NULL
             AND answered=0 AND expires_ms>?2 AND seq>?3
             AND (from_addr IN (SELECT value FROM json_each(?5))
                  OR (action='mac.check' AND from_addr IN (SELECT value FROM json_each(?4))))
             ORDER BY seq LIMIT 50"
        ),
        &[
            &mac.id,
            &(now() * 1000),
            &cursor,
            &serde_json::to_string(&reach).unwrap(),
            &serde_json::to_string(&ticked).unwrap(),
        ],
    )
}

/// `GET /v1/computer/live` (signed): SSE. `event: mac` = a request (`id:` its cursor), `event: places` = the
/// places list when it changed (reach, ticks, a workspace's seal key). `Last-Event-ID` resumes after a cursor.
/// Ends when the Mac is signed out, blocked or removed.
async fn live(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
) -> Res<Response> {
    let start = h
        .get("last-event-id")
        .and_then(|v| v.to_str().ok())
        .filter(|s| !s.is_empty())
        .map(|s| {
            decode_cursor(s)
                .ok_or_else(|| invalid("`Last-Event-ID` is not a place in this stream."))
        })
        .transpose()?
        .unwrap_or(0);
    let (id, tok) = {
        let c = app.db.lock().unwrap();
        let id = computer_auth(&app, &c, &h, &method, &uri, b"")?.id;
        let tok: String = c.query_row("SELECT token_hash FROM phones WHERE id=?1", [&id], |r| {
            r.get(0)
        })?;
        (id, tok)
    };
    let key = mac_stream_key(&id);
    {
        let mut m = app.feed_streams.lock().unwrap();
        let n = m.entry(key.clone()).or_insert(0);
        if *n >= LIVE_STREAMS {
            return Err(err(
                StatusCode::TOO_MANY_REQUESTS,
                "too_many_streams",
                format!("This Mac already has {LIVE_STREAMS} open streams. Close one first."),
            ));
        }
        *n += 1;
    }
    let slot = StreamSlot {
        app: app.clone(),
        key,
    };
    let stopping = app.stopping();
    let body = futures_util::stream::unfold(
        (
            start,
            std::collections::VecDeque::<Event>::new(),
            String::new(),
        ),
        move |(mut cursor, mut queue, mut places_sent)| {
            let (app, id, tok) = (app.clone(), id.clone(), tok.clone());
            async move {
                loop {
                    if let Some(e) = queue.pop_front() {
                        return Some((e, (cursor, queue, places_sent)));
                    }
                    let notified = app.notify.notified();
                    tokio::pin!(notified);
                    notified.as_mut().enable();
                    {
                        let c = app.db.lock().unwrap();
                        let _ = sweep_expired(&c);
                        let Ok(Some(mac)) = mac_row(&c, &id) else {
                            return None; // signed out, blocked, removed, Reset
                        };
                        // signed in again: the stream of the old token ends
                        let cur: Option<String> = c
                            .query_row("SELECT token_hash FROM phones WHERE id=?1", [&id], |r| {
                                r.get(0)
                            })
                            .ok()
                            .flatten();
                        if cur.as_deref() != Some(tok.as_str()) {
                            return None;
                        }
                        let _ = c.execute(
                            "UPDATE phones SET last_seen=?2 WHERE id=?1",
                            params![id, now()],
                        );
                        if let Ok(p) = places_json(&c, &mac) {
                            let s = p.to_string();
                            if s != places_sent {
                                queue.push_back(Event::default().event("places").data(&s));
                                places_sent = s;
                            }
                        }
                        match pending(&c, &mac, cursor) {
                            Ok(rows) => {
                                for r in rows {
                                    cursor = r.seq;
                                    queue.push_back(
                                        Event::default()
                                            .id(encode_cursor(r.seq))
                                            .event("mac")
                                            .data(item_json(&r).to_string()),
                                    );
                                }
                            }
                            Err(e) => {
                                tracing::warn!("mac stream: {e}");
                                return None;
                            }
                        }
                    }
                    if queue.is_empty() {
                        tokio::select! {
                            _ = &mut notified => {}
                            _ = tokio::time::sleep(Duration::from_secs(15)) => {}
                        }
                    }
                }
            }
        },
    )
    .take_until(stopping)
    .map(move |e| {
        let _open = &slot;
        Ok::<_, Infallible>(e)
    });
    Ok(Sse::new(body)
        .keep_alive(
            KeepAlive::new()
                .interval(Duration::from_secs(25))
                .text(" ping"),
        )
        .into_response())
}

/// `POST /v1/computer/ack` `{id}` (signed): the Mac took the request (it opened it). Its 2 minutes end; its file
/// goes. 200 taken (also again), 410 expired (too late: the workspace was told `not_delivered`).
async fn mac_ack(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    body: Bytes,
) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let id = v["id"].as_str().unwrap_or_default().to_string();
    let blob = take_request(&app, &method, &uri, &h, &body, &id)?;
    if let Some(b) = blob {
        delete_files(&app, vec![b]).await;
    }
    Ok(Json(json!({"id": id, "status": "taken"})))
}

fn take_request(
    app: &AppState,
    method: &Method,
    uri: &Uri,
    h: &HeaderMap,
    body: &[u8],
    id: &str,
) -> Res<Option<String>> {
    let c = app.db.lock().unwrap();
    let mac = computer_auth(app, &c, h, method, uri, body)?;
    sweep_expired(&c)?;
    type Row = (String, Option<i64>, Option<String>, Option<String>, String);
    let row: Option<Row> = c
        .query_row(
            "SELECT from_addr, taken_at, status, blob_id, COALESCE(action,'') FROM mac_msgs
             WHERE id=?1 AND kind='req' AND to_addr=?2",
            params![id, mac.id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
        )
        .optional()?;
    let Some((ws, taken, status, blob, action)) = row else {
        return Err(not_found("No such request for this Mac."));
    };
    if taken.is_some() {
        return Ok(None);
    }
    if status.is_some() {
        return Err(gone("This request ran out before the Mac took it."));
    }
    if !reachable(&c, &mac, &ws, action != "mac.check")? {
        return Err(not_reachable());
    }
    c.execute(
        "UPDATE mac_msgs SET taken_at=?2 WHERE id=?1",
        params![id, now()],
    )?;
    if let Some(b) = &blob {
        c.execute("DELETE FROM mac_blobs WHERE id=?1", [b])?;
    }
    Ok(blob)
}

/// `POST /v1/computer/results` `{envelope}` (signed call; the message signed with the Mac's sign key, sig_v 2,
/// purpose `msg`): a `mac_result` answering a request to this Mac, or a `mac_check` step of the key check.
async fn mac_send(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let (code, out, gone) = store_answer(&app, &method, &uri, &h, &body)?;
    delete_files(&app, gone).await;
    Ok((code, out))
}

/// Checks and stores what the Mac sent; also gives back the files to delete (outside the lock).
fn store_answer(
    app: &AppState,
    method: &Method,
    uri: &Uri,
    h: &HeaderMap,
    body: &Bytes,
) -> Res<(StatusCode, Json<Value>, Vec<String>)> {
    let c = app.db.lock().unwrap();
    let mac = computer_auth(app, &c, h, method, uri, body)?;
    let v = parse_body(body)?;
    let env = v["envelope"].clone();
    let signed = macsig::verify(&env, "msg", &mac.sign_key).map_err(sig_refused)?;
    let m =
        msgsig::read_strict_json(&signed).map_err(|_| sig_refused(SigError::BadJson("result")))?;
    let bad = |f: &'static str| sig_refused(SigError::BadField(f));
    if m.get("v").and_then(Value::as_i64) != Some(1) {
        return Err(bad("v"));
    }
    if m.get("from").and_then(Value::as_str) != Some(mac.id.as_str()) {
        return Err(sig_refused(SigError::WrongSender));
    }
    let to = m
        .get("to")
        .and_then(Value::as_str)
        .filter(|s| valid_id(s, "ws_", 10))
        .ok_or_else(|| bad("to"))?
        .to_string();
    int_field(&m, "created_ms")?;
    let digest = sha256_hex(&signed);
    let kind = match m.get("type").and_then(Value::as_str) {
        Some("mac_result") => "res",
        Some("mac_check") => "check",
        _ => return Err(bad("type")),
    };
    let (id, reply_to, status, sealed) = if kind == "res" {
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
            &["decided", "reason", "sealed"],
        )?;
        let id = m["id"]
            .as_str()
            .filter(|s| valid_mid(s, "ma_"))
            .ok_or_else(|| bad("id"))?;
        let reply = m["reply_to"]
            .as_str()
            .filter(|s| valid_mid(s, "mq_"))
            .ok_or_else(|| bad("reply_to"))?;
        let status = m["status"]
            .as_str()
            .filter(|s| RESULT_STATUS.contains(s))
            .ok_or_else(|| bad("status"))?;
        if m.get("decided")
            .is_some_and(|d| !d.as_str().is_some_and(|d| DECIDED.contains(&d)))
        {
            return Err(bad("decided"));
        }
        if m.get("reason").is_some_and(|r| {
            !r.as_str().is_some_and(|r| {
                !r.is_empty()
                    && r.len() <= 40
                    && r.bytes().all(|b| b.is_ascii_lowercase() || b == b'_')
            })
        }) {
            return Err(bad("reason"));
        }
        let sealed = match m.get("sealed") {
            Some(s) if matches!(status, "done" | "failed") => Some(read_sealed(s)?),
            Some(_) => return Err(bad("sealed")),
            None => None,
        };
        (
            id.to_string(),
            Some(reply.to_string()),
            Some(status.to_string()),
            sealed,
        )
    } else {
        exact_keys(
            &m,
            &[
                "v",
                "id",
                "from",
                "to",
                "type",
                "round",
                "step",
                "value",
                "created_ms",
            ],
            &[],
        )?;
        let id = m["id"]
            .as_str()
            .filter(|s| valid_mid(s, "mk_"))
            .ok_or_else(|| bad("id"))?;
        if !m["round"].as_str().is_some_and(|r| valid_mid(r, "kr_")) {
            return Err(bad("round"));
        }
        if !matches!(m["step"].as_str(), Some("commit" | "reveal")) {
            return Err(bad("step"));
        }
        if !m["value"]
            .as_str()
            .and_then(msgsig::b64url_decode_strict)
            .is_some_and(|b| b.len() == 32)
        {
            return Err(bad("value"));
        }
        (id.to_string(), None, None, None)
    };
    let seen: Option<Option<String>> = c
        .query_row("SELECT digest FROM mac_msgs WHERE id=?1", [&id], |r| {
            r.get(0)
        })
        .optional()?;
    if let Some(old) = seen {
        if old.as_deref() == Some(digest.as_str()) {
            return Ok((
                StatusCode::OK,
                Json(json!({"id": id, "status": "duplicate"})),
                vec![],
            ));
        }
        return Err(sig_refused(SigError::Replayed));
    }
    if !reachable(&c, &mac, &to, kind == "res")? {
        return Err(not_reachable());
    }
    let mut gone: Vec<String> = vec![];
    let tx = c.unchecked_transaction()?;
    if kind == "check" {
        step_room(&c, kind, &mac.id, &to, &signed)?;
    }
    if let Some(reply) = &reply_to {
        // one answer per request, to the workspace that sent it to this Mac
        let n = c.execute(
            "UPDATE mac_msgs SET answered=1, taken_at=COALESCE(taken_at, ?4) WHERE id=?1 AND kind='req'
             AND to_addr=?2 AND from_addr=?3 AND answered=0",
            params![reply, mac.id, to, now()],
        )?;
        // the request's file goes with its answer (as when it is taken)
        if n == 1 {
            gone.extend(
                c.query_row(
                    "DELETE FROM mac_blobs WHERE id=(SELECT blob_id FROM mac_msgs WHERE id=?1 AND blob_id IS NOT NULL)
                     RETURNING id",
                    [reply],
                    |r| r.get::<_, String>(0),
                )
                .optional()?,
            );
        }
        if n != 1 {
            return Err(err(
                StatusCode::CONFLICT,
                "no_request",
                "There is no open request from this workspace to this Mac with that id.",
            ));
        }
    }
    let blob = match &sealed {
        Some(s) => claim_blob(&c, s, &mac.id, &id)?,
        None => None,
    };
    let size = match &sealed {
        Some(Sealed::Inline(n)) => *n as i64,
        Some(Sealed::Blob(_, n, _)) => *n,
        None => 0,
    };
    c.execute(
        "INSERT INTO mac_msgs(id,kind,from_addr,to_addr,reply_to,status,envelope,digest,blob_id,size,created_at)
         VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11)",
        params![id, kind, mac.id, to, reply_to, status, env.to_string(), digest, blob, size, now()],
    )?;
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok((
        StatusCode::CREATED,
        Json(json!({"id": id, "status": "stored"})),
        gone,
    ))
}

// ---------- sealed files ----------

pub(crate) struct UploadSlot {
    key: String,
}

static SENDER_UPLOADS: std::sync::Mutex<Option<HashMap<String, usize>>> =
    std::sync::Mutex::new(None);

pub(crate) fn take_upload(sender: &str) -> Res<UploadSlot> {
    let mut g = SENDER_UPLOADS.lock().unwrap_or_else(|e| e.into_inner());
    let m = g.get_or_insert_with(HashMap::new);
    let n = m.entry(sender.to_string()).or_insert(0);
    if *n >= UPLOADS_PER_SENDER {
        return Err(err(
            StatusCode::TOO_MANY_REQUESTS,
            "busy",
            "Two files are on their way already. Send this one when one is done.",
        ));
    }
    *n += 1;
    Ok(UploadSlot {
        key: sender.to_string(),
    })
}

impl Drop for UploadSlot {
    fn drop(&mut self) {
        let mut g = SENDER_UPLOADS.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(m) = g.as_mut() {
            if let Some(n) = m.get_mut(&self.key) {
                *n = n.saturating_sub(1);
                if *n == 0 {
                    m.remove(&self.key);
                }
            }
        }
    }
}

fn bytes_today(c: &Connection, sender: &str) -> rusqlite::Result<(i64, Option<i64>)> {
    c.query_row(
        "SELECT COALESCE(SUM(n),0), MIN(at) FROM mac_counts WHERE kind='bytes' AND (ws=?1 OR mac=?1) AND at>?2",
        params![sender, now() - 86_400],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )
}

pub(crate) const MAX_SEALED_FILE: usize = MAX_PLAIN_FILE + SEAL_OVERHEAD + 4;

/// Store one sealed file of `sender` (the relay seals it again at rest). `is_ws` says which side counts it.
pub(crate) async fn upload(
    app: &AppState,
    sender: &str,
    is_ws: bool,
    h: &HeaderMap,
    body: Body,
) -> MRes<Json<Value>> {
    if let Some(n) = h
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<usize>().ok())
    {
        if n > MAX_SEALED_FILE {
            return Err(too_large("A file to or from a Mac can be at most 25 MB.").into());
        }
    }
    {
        let c = app.db.lock().unwrap();
        let (n, first) = bytes_today(&c, sender)?;
        let announced = h
            .get(header::CONTENT_LENGTH)
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.parse::<i64>().ok())
            .unwrap_or(0);
        if n + announced > limits(&c).bytes_per_day {
            return Err(MacErr::Limited(
                first.map_or(86_400, |f| f + 86_400 - now()),
                "The files for today are used up.",
            ));
        }
    }
    let _slot = take_upload(sender)?;
    let read = crate::api::read_capped(
        app,
        &UPLOADS,
        body,
        MAX_SEALED_FILE,
        "A file to or from a Mac can be at most 25 MB.",
    );
    let (mut buf, sha) = tokio::time::timeout(Duration::from_secs(UPLOAD_SECS), read)
        .await
        .map_err(|_| {
            err(
                StatusCode::REQUEST_TIMEOUT,
                "request_timeout",
                "The upload took too long. Try again.",
            )
        })??;
    if buf.len() < SEAL_OVERHEAD + 4 || &buf[..4] != MAGIC {
        return Err(invalid("This is not a sealed file (OMS1).").into());
    }
    let size = buf.len();
    let id = rand_id("b_", 16);
    crate::crypto::seal_in_place(&app.key, &format!("mac:{id}"), &mut buf);
    let _ = tokio::fs::create_dir_all(blob_dir(app)).await;
    crate::api::store_blob(&blob_path(app, &id), &buf)
        .await
        .map_err(internal)?;
    drop(buf);
    let stored = {
        let c = app.db.lock().unwrap();
        let (ws, mac) = if is_ws { (sender, "") } else { ("", sender) };
        c.execute(
            "INSERT INTO mac_blobs(id,uploader,size,sha256,created_at) VALUES(?1,?2,?3,?4,?5)",
            params![id, sender, size as i64, sha, now()],
        )
        .and_then(|_| {
            c.execute(
                "INSERT INTO mac_counts(at,kind,ws,mac,n) VALUES(?1,'bytes',?2,?3,?4)",
                params![now(), ws, mac, size as i64],
            )
        })
    };
    if let Err(e) = stored {
        let _ = tokio::fs::remove_file(blob_path(app, &id)).await;
        return Err(MacErr::Api(e.into()));
    }
    Ok(Json(json!({"blob_id": id, "size": size, "sha256": sha})))
}

/// Hand a file to the addressee of the stored message that names it (while that message is stored).
pub(crate) async fn download(app: &AppState, me: &str, id: &str) -> Res<Response> {
    {
        let c = app.db.lock().unwrap();
        let ok: bool = c.query_row(
            "SELECT EXISTS(SELECT 1 FROM mac_blobs b JOIN mac_msgs m ON m.id=b.named_by
             WHERE b.id=?1 AND m.blob_id=?1 AND m.to_addr=?2 AND m.from_addr=b.uploader
               AND (m.kind NOT IN ('req','rreq') OR (m.status IS NULL AND m.answered=0 AND m.taken_at IS NULL AND m.expires_ms>?3)))",
            params![id, me, now() * 1000],
            |r| r.get(0),
        )?;
        if !ok {
            return Err(not_found("No such file."));
        }
    }
    let raw = tokio::fs::read(blob_path(app, id))
        .await
        .map_err(|_| not_found("No such file."))?;
    let plain = crate::crypto::open(&app.key, &format!("mac:{id}"), &raw)
        .ok_or_else(|| internal("mac blob does not decrypt"))?;
    Ok((
        [
            (header::CONTENT_TYPE, "application/octet-stream"),
            (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
            (header::CONTENT_DISPOSITION, "attachment"),
            (header::CACHE_CONTROL, "no-store"),
        ],
        plain,
    )
        .into_response())
}

async fn ws_upload(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Body,
) -> MRes<(StatusCode, Json<Value>)> {
    let ws = {
        let c = app.db.lock().unwrap();
        let ws = auth::workspace(&c, &h)?;
        // only a workspace with the Mac part on (the admin's switch and its own) sends files to a Mac
        let on: bool = c.query_row(
            "SELECT mac_on=1 AND mac_ws_on=1 FROM workspaces WHERE id=?1",
            [&ws],
            |r| r.get(0),
        )?;
        if !on {
            return Err(not_reachable().into());
        }
        ws
    };
    Ok((
        StatusCode::CREATED,
        upload(&app, &ws, true, &h, body).await?,
    ))
}

async fn ws_download(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Response> {
    let ws = {
        let c = app.db.lock().unwrap();
        auth::workspace(&c, &h)?
    };
    download(&app, &ws, &id).await
}

/// The Mac's upload: the signature covers the body hash, so the token is checked first and the signature once the
/// body is in (`X-Orch-Mac-Sig` over the SHA-256 of the sealed bytes).
async fn mac_upload(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    body: Body,
) -> MRes<(StatusCode, Json<Value>)> {
    let id = {
        let c = app.db.lock().unwrap();
        let id = computer_token(&c, &h)?;
        mac_row(&c, &id)?.ok_or_else(unauthorized)?;
        id
    };
    // read once, check the signature over exactly these bytes, then store them
    let read = crate::api::read_capped(
        &app,
        &UPLOADS,
        body,
        MAX_SEALED_FILE,
        "A file to or from a Mac can be at most 25 MB.",
    );
    let _slot = take_upload(&id)?;
    let (buf, _) = tokio::time::timeout(Duration::from_secs(UPLOAD_SECS), read)
        .await
        .map_err(|_| {
            err(
                StatusCode::REQUEST_TIMEOUT,
                "request_timeout",
                "The upload took too long. Try again.",
            )
        })??;
    {
        let c = app.db.lock().unwrap();
        let mac = computer_auth(&app, &c, &h, &method, &uri, &buf)?;
        if mac.id != id {
            return Err(unauthorized().into());
        }
    }
    drop(_slot);
    let body = Body::from(buf);
    Ok((
        StatusCode::CREATED,
        upload(&app, &id, false, &h, body).await?,
    ))
}

async fn mac_download(
    State(app): State<AppState>,
    method: Method,
    uri: Uri,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Response> {
    let me = {
        let c = app.db.lock().unwrap();
        computer_auth(&app, &c, &h, &method, &uri, b"")?.id
    };
    download(&app, &me, &id).await
}

// ---------- admin ----------

/// The admin turns "May use a person's Mac" on or off for a workspace.
async fn admin_switch(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(ws): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let v = parse_body(&body)?;
    let Some(on) = v["on"].as_bool() else {
        return Err(invalid("`on` must be true or false."));
    };
    let c = app.db.lock().unwrap();
    if !store::ws_exists(&c, &ws) {
        return Err(not_found("No such workspace."));
    }
    c.execute(
        "UPDATE workspaces SET mac_on=?2, mac_by='admin', mac_at=?3 WHERE id=?1",
        params![ws, on as i64, now()],
    )?;
    let name = store::ws_name(&c, &ws).unwrap_or_default();
    crate::webapp::history(
        &c,
        "mac_switch",
        "admin",
        &format!(
            "May use a person's Mac turned {} for {name}",
            if on { "on" } else { "off" }
        ),
    );
    let out = switch_json(&c, &ws);
    drop(c);
    app.notify.notify_waiters();
    Ok(Json(out))
}

fn computer_names(
    c: &Connection,
    id: &str,
) -> rusqlite::Result<Option<(String, String, String, String)>> {
    c.query_row(
        "SELECT p.name, pe.name, m.person, m.sign_key FROM phones p JOIN computers m ON m.id=p.id
         LEFT JOIN people pe ON pe.id=m.person WHERE p.id=?1 AND p.kind='computer'",
        [id],
        |r| {
            Ok((
                r.get(0)?,
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                r.get(2)?,
                r.get(3)?,
            ))
        },
    )
    .optional()
}

/// Sign out: the Mac's token ends at once; it may sign in again with the person's account and code.
async fn admin_signout(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<StatusCode> {
    auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    let Some((name, pname, _, _)) = computer_names(&c, &id)? else {
        return Err(not_found("No such Mac."));
    };
    end_mac(&c, &id)?;
    crate::webapp::history(
        &c,
        "mac_signout",
        "admin",
        &format!("The admin signed out {name} of {pname}"),
    );
    drop(c);
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

/// Block: the Mac is removed and its sign key refused at every sign-in until the admin unblocks it.
async fn admin_block(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<StatusCode> {
    auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    let Some((name, pname, person, key)) = computer_names(&c, &id)? else {
        return Err(not_found("No such Mac."));
    };
    let tx = c.unchecked_transaction()?;
    end_mac(&c, &id)?;
    c.execute(
        "INSERT OR REPLACE INTO computer_blocks(person, sign_key, name, at) VALUES(?1,?2,?3,?4)",
        params![person, key, name, now()],
    )?;
    crate::idle::remove_phone(&c, &id)?;
    c.execute("DELETE FROM computers WHERE id=?1", [&id])?;
    crate::webapp::history(
        &c,
        "mac_block",
        "admin",
        &format!("The admin blocked {name} of {pname}"),
    );
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

async fn admin_unblock(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((person, key)): Path<(String, String)>,
) -> Res<StatusCode> {
    auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    let name: Option<String> = c
        .query_row(
            "DELETE FROM computer_blocks WHERE person=?1 AND sign_key=?2 RETURNING name",
            params![person, key],
            |r| r.get(0),
        )
        .optional()?;
    let Some(name) = name else {
        return Err(not_found("No such blocked Mac."));
    };
    crate::webapp::history(
        &c,
        "mac_unblock",
        "admin",
        &format!("The admin unblocked {name}"),
    );
    Ok(StatusCode::NO_CONTENT)
}

/// The blocked Macs whose person was removed: they show on no person, and the admin may still unblock them (the same
/// `DELETE /admin/api/people/<person>/mac-blocks/<key>`).
async fn admin_left_blocks(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    let items: Vec<Value> = c
        .prepare(
            "SELECT person, sign_key, name, at FROM computer_blocks WHERE person NOT IN (SELECT id FROM people)
             ORDER BY at DESC",
        )?
        .query_map([], |r| {
            let mut b = block_json(r.get(1)?, r.get(2)?, r.get(3)?);
            b["person"] = r.get::<_, String>(0)?.into();
            Ok(b)
        })?
        .collect::<Result<_, _>>()?;
    Ok(Json(json!({ "items": items })))
}

fn block_json(key: String, name: String, at: i64) -> Value {
    json!({"key": key, "name": name,
        "fingerprint": macsig::fingerprint(&hex::decode(&key).unwrap_or_default()), "at": fmt_time(at)})
}

/// The person's Macs for the People page: `[{id, name, last_seen, online, signed_in, fingerprint}]`, and the
/// Macs the admin blocked: `[{key, name, fingerprint, at}]`.
pub fn macs_of(
    app_streams: Option<&AppState>,
    c: &Connection,
    person: &str,
) -> rusqlite::Result<(Vec<Value>, Vec<Value>)> {
    let mut st = c.prepare(
        "SELECT p.id, p.name, p.last_seen, p.token_hash IS NOT NULL, m.sign_key FROM phones p
         JOIN computers m ON m.id=p.id WHERE p.kind='computer' AND p.person_id=?1
         ORDER BY COALESCE(p.last_seen,0) DESC",
    )?;
    let rows: Vec<(String, String, Option<i64>, bool, String)> = st
        .query_map([person], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
        })?
        .collect::<Result<_, _>>()?;
    let macs = rows
        .into_iter()
        .map(|(id, name, seen, on, key)| {
            let online = on
                && (app_streams.is_some_and(|a| mac_online(a, &id))
                    || seen.is_some_and(|s| now() - s < 60));
            json!({"id": id, "name": name, "last_seen": seen.map(fmt_time), "online": online,
                "signed_in": on, "fingerprint": macsig::fingerprint(&hex::decode(&key).unwrap_or_default())})
        })
        .collect();
    let blocks = c
        .prepare("SELECT sign_key, name, at FROM computer_blocks WHERE person=?1 ORDER BY at DESC")?
        .query_map([person], |r| {
            Ok(block_json(r.get(0)?, r.get(1)?, r.get(2)?))
        })?
        .collect::<Result<_, _>>()?;
    Ok((macs, blocks))
}

async fn admin_limits(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    Ok(Json(limits_json(&limits(&c))))
}

async fn put_limits(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let cur = limits(&c);
    let n = |k: &str, d: i64, max: i64| -> Res<i64> {
        match v.get(k) {
            None => Ok(d),
            Some(x) => x
                .as_i64()
                .filter(|n| (1..=max).contains(n))
                .ok_or_else(|| invalid(format!("`{k}` must be a whole number from 1 to {max}."))),
        }
    };
    let l = Limits {
        pair_per_minute: n("pair_per_minute", cur.pair_per_minute, 600)?,
        pair_per_day: n("pair_per_day", cur.pair_per_day, 100_000)?,
        mac_per_day: n("mac_per_day", cur.mac_per_day, 100_000)?,
        bytes_per_day: n("bytes_per_day", cur.bytes_per_day, 100 * 1024 * 1024 * 1024)?,
        ctl_per_minute: n("ctl_per_minute", cur.ctl_per_minute, 600)?,
        ctl_per_day: n("ctl_per_day", cur.ctl_per_day, 100_000)?,
    };
    c.execute(
        "INSERT INTO settings(k,v) VALUES(?1,?2) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
        params![LIMITS_KEY, limits_json(&l).to_string().into_bytes()],
    )?;
    crate::webapp::history(&c, "mac_limits", "admin", "Mac limits changed");
    Ok(Json(limits_json(&l)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_are_26_crockford_characters() {
        assert!(valid_mid("mq_0123456789ABCDEFGHJKMNPQRS", "mq_"));
        assert!(!valid_mid("mq_0123456789ABCDEFGHJKMNPQRI", "mq_")); // I is not Crockford
        assert!(!valid_mid("mq_0123456789abcdefghjkmnpqrs", "mq_"));
        assert!(!valid_mid("ma_0123456789ABCDEFGHJKMNPQRS", "mq_"));
    }

    #[test]
    fn call_text_joins_with_zero_bytes() {
        let t = call_text("https://r.example", "GET", "/v1/computer/places", b"", 5);
        let want = b"orch-mac-req\0https://r.example\0GET\0/v1/computer/places\0e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855\x005";
        assert_eq!(t, want.to_vec());
    }

    #[test]
    fn names_are_plain() {
        assert!(device_name(&json!("Severin's MacBook")).is_some());
        assert!(device_name(&json!("evil\u{202E}name")).is_none());
        assert!(device_name(&json!("")).is_none());
        assert!(device_name(&json!("a\nb")).is_none());
    }
}
