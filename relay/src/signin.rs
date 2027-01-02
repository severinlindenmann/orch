//! Sign in with the relay (Login 3, ORCH-3033; the contract is contracts/relay-signin.md). The relay keeps
//! people (fixed id `rp_…`, name, password, authenticator, recovery codes, outside accounts) and which workspaces
//! each may open. A workspace starts a sign-in flow over its own token; the person signs in on the relay's pages
//! (signin_pages.rs, outside providers in signin_oidc.rs); the browser goes back with a one-time code the
//! workspace exchanges, with its PKCE verifier, for a hand-over checked with the relay's Ed25519 key (the ticket).
//!
//! This file: the tables, the workspace API, the admin API and the small pieces (TOTP, ticket, key) the pages use.
use crate::api::parse_body;
use crate::crypto::{self, Key};
use crate::error::*;
use crate::state::AppState;
use crate::util::*;
use crate::{auth, store};
use axum::body::Bytes;
use axum::extract::{Path, Query, State};
use axum::http::{HeaderMap, StatusCode};
use axum::routing::{get, post, put};
use axum::{Json, Router};
use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
use base64::Engine;
use ed25519_dalek::{Signer, SigningKey};
use hmac::{Hmac, Mac};
use rand::{Rng, RngCore};
use rusqlite::{params, params_from_iter, Connection, OptionalExtension};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use unicode_normalization::UnicodeNormalization;

/// A flow is open this long (contract: 10 min).
pub const FLOW_SECS: i64 = 600;
/// A one-time code works this long.
pub const CODE_SECS: i64 = 60;
/// A setup link works this long.
pub const SETUP_SECS: i64 = 24 * 3600;
/// After setup, the browser may link an outside account this long.
pub const LINK_SECS: i64 = 15 * 60;
/// Wrong tries per person (and per typed name) in the window, then a wait.
pub const PERSON_WRONG_MAX: i64 = 5;
pub const PERSON_WRONG_SECS: i64 = 15 * 60;
/// Failures per client address in the window.
pub const ADDR_FAIL_MAX: i64 = 30;
pub const ADDR_FAIL_SECS: i64 = 3600;
/// A browser that signed a person in stays known this long: it keeps its own count of wrong tries for that
/// person, so strangers who use up the person's count do not lock it out (ORCH-3771).
pub const KNOWN_SECS: i64 = 90 * 24 * 3600;
/// Flows per workspace per hour, and open at once.
pub const FLOWS_PER_HOUR: i64 = 60;
pub const FLOWS_OPEN: i64 = 20;
pub const MIN_PASSWORD: usize = 12;
pub const MAX_PASSWORD: usize = 1024;
pub const RECOVERY_CODES: usize = 10;

/// Live state of the sign-in parts (the outside providers' discovery cache).
#[derive(Default)]
pub struct Live {
    pub oidc: crate::signin_oidc::Cache,
}

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS people(id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT, created_at INTEGER NOT NULL,
            pw_hash TEXT, totp BLOB, totp_pending BLOB, totp_step INTEGER NOT NULL DEFAULT 0,
            setup_hash TEXT, setup_exp INTEGER, link_hash TEXT, link_exp INTEGER);
        CREATE UNIQUE INDEX IF NOT EXISTS people_name ON people(name COLLATE NOCASE);
        CREATE TABLE IF NOT EXISTS person_recovery(person TEXT NOT NULL, hash TEXT NOT NULL, used_at INTEGER,
            PRIMARY KEY(person, hash));
        CREATE TABLE IF NOT EXISTS person_rights(person TEXT NOT NULL, workspace TEXT NOT NULL, access TEXT NOT NULL,
            PRIMARY KEY(person, workspace));
        CREATE TABLE IF NOT EXISTS person_links(issuer TEXT NOT NULL, subject TEXT NOT NULL, person TEXT NOT NULL,
            provider TEXT NOT NULL, created_at INTEGER NOT NULL, PRIMARY KEY(issuer, subject));
        CREATE TABLE IF NOT EXISTS signin_flows(id TEXT PRIMARY KEY, workspace TEXT NOT NULL, state TEXT NOT NULL,
            nonce TEXT NOT NULL, challenge TEXT NOT NULL, return_to TEXT NOT NULL, created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL, step TEXT NOT NULL DEFAULT 'start', browser_hash TEXT, person TEXT, amr TEXT);
        CREATE INDEX IF NOT EXISTS signin_flows_ws ON signin_flows(workspace, created_at);
        CREATE TABLE IF NOT EXISTS signin_codes(hash TEXT PRIMARY KEY, flow TEXT NOT NULL, workspace TEXT NOT NULL,
            person TEXT NOT NULL, amr TEXT NOT NULL, nonce TEXT NOT NULL, challenge TEXT NOT NULL, expires_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS signin_oidc(state_hash TEXT PRIMARY KEY, kind TEXT NOT NULL, target TEXT NOT NULL,
            provider TEXT NOT NULL, nonce TEXT NOT NULL, verifier BLOB NOT NULL, browser_hash TEXT NOT NULL,
            expires_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS signin_failures(k TEXT NOT NULL, at INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS signin_failures_k ON signin_failures(k, at);
        CREATE INDEX IF NOT EXISTS person_rights_ws ON person_rights(workspace);
        CREATE TABLE IF NOT EXISTS signin_known(hash TEXT NOT NULL, person TEXT NOT NULL, expires_at INTEGER NOT NULL,
            PRIMARY KEY(hash, person));",
    )?;
    // The address the relay may send people back to (admin "Dashboard address"), and the person a phone belongs to.
    crate::store::add_column(c, "workspaces", "dashboard_url TEXT")?;
    // ORCH-4461: its other addresses (a JSON list); `dashboard_url` stays the main one, the one every list shows
    crate::store::add_column(c, "workspaces", "dashboard_more TEXT")?;
    crate::store::add_column(c, "phones", "person_id TEXT")?;
    // ORCH-4844: the network that started the flow (`addr_site`), for `make_room`
    crate::store::add_column(c, "signin_flows", "site TEXT")?;
    // ORCH-4504: a workspace a phone or browser dropped itself, or that dropped it (a lost phone): it stays off that
    // device's derived list until the device is removed
    c.execute(
        "CREATE TABLE IF NOT EXISTS phone_drops(phone TEXT NOT NULL, ws TEXT NOT NULL, PRIMARY KEY(phone, ws))",
        [],
    )?;
    // ORCH-4504: the person's "Phones and browsers" switch, on by default
    crate::store::add_column(c, "people", "devices INTEGER NOT NULL DEFAULT 1")?;
    // The person's generation: raised by every admin Reset, carried in the ticket and the check, so after a Reset
    // the person is signed out of every workspace.
    crate::store::add_column(c, "people", "gen INTEGER NOT NULL DEFAULT 0")?;
    Ok(())
}

/// Drop what has ended. Flows stay an hour so the per-hour count sees them; the web app's own stay a day, so a
/// sign-in page left open still knows its way back to /app (ORCH-4938).
pub fn purge(c: &Connection, now: i64) {
    let _ = c.execute(
        "DELETE FROM signin_flows WHERE expires_at<?1 AND created_at<CASE workspace WHEN ?3 THEN ?4 ELSE ?2 END",
        params![now, now - 3600, crate::webapp::APP_FLOW, now - 86400],
    );
    let _ = c.execute("DELETE FROM signin_codes WHERE expires_at<?1", [now]);
    let _ = c.execute("DELETE FROM signin_oidc WHERE expires_at<?1", [now]);
    let _ = c.execute("DELETE FROM signin_known WHERE expires_at<?1", [now]);
    let _ = c.execute(
        "DELETE FROM signin_failures WHERE at<?1",
        [now - ADDR_FAIL_SECS.max(PERSON_WRONG_SECS)],
    );
}

// ---------- small pieces ----------

/// The relay's sign-in key: seed = SHA-256("orch-relay signin v1" ‖ master key). No key file of its own.
pub fn handover_key(master: &Key) -> SigningKey {
    let seed: [u8; 32] = Sha256::new()
        .chain_update(b"orch-relay signin v1")
        .chain_update(master)
        .finalize()
        .into();
    SigningKey::from_bytes(&seed)
}

pub fn public_key_b64(master: &Key) -> String {
    B64URL.encode(handover_key(master).verifying_key().to_bytes())
}

/// The hand-over text: compact JSON, keys in the contract's order.
#[allow(clippy::too_many_arguments)]
pub fn ticket_text(
    iss: &str,
    aud: &str,
    sub: &str,
    name: &str,
    right: &str,
    nonce: &str,
    iat: i64,
    amr: &[String],
    gen: i64,
) -> String {
    let s = |x: &str| serde_json::to_string(x).unwrap();
    format!(
        "{{\"v\":1,\"iss\":{},\"aud\":{},\"sub\":{},\"name\":{},\"right\":{},\"nonce\":{},\"iat\":{},\"exp\":{},\"amr\":{},\"gen\":{}}}",
        s(iss),
        s(aud),
        s(sub),
        s(name),
        s(right),
        s(nonce),
        iat,
        iat + CODE_SECS,
        serde_json::to_string(amr).unwrap(),
        gen
    )
}

/// RFC 6238 TOTP (HMAC-SHA-1) for time step `step`, `digits` long.
pub fn totp(secret: &[u8], step: u64, digits: u32) -> String {
    let mut m = Hmac::<sha1::Sha1>::new_from_slice(secret).expect("hmac key");
    m.update(&step.to_be_bytes());
    let h = m.finalize().into_bytes();
    let o = (h[19] & 0x0f) as usize;
    let bin = (u32::from(h[o] & 0x7f) << 24)
        | (u32::from(h[o + 1]) << 16)
        | (u32::from(h[o + 2]) << 8)
        | u32::from(h[o + 3]);
    format!(
        "{:0width$}",
        bin % 10u32.pow(digits),
        width = digits as usize
    )
}

/// The step a 6-digit code matches (30 s steps, one step either side), only if it is newer than `last`
/// (a used code never works twice).
pub fn totp_check(secret: &[u8], code: &str, now: i64, last: i64) -> Option<i64> {
    if code.len() != 6 || !code.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let cur = now.div_euclid(30);
    let mut hit = None;
    for s in [cur - 1, cur, cur + 1] {
        if s > last && s >= 0 && ct_eq(&totp(secret, s as u64, 6), code) && hit.is_none() {
            hit = Some(s);
        }
    }
    hit
}

/// RFC 4648 base32 without padding (the authenticator key).
pub fn base32(data: &[u8]) -> String {
    const A: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    let mut out = String::new();
    let (mut buf, mut bits) = (0u32, 0u32);
    for &b in data {
        buf = (buf << 8) | u32::from(b);
        bits += 8;
        while bits >= 5 {
            out.push(A[((buf >> (bits - 5)) & 31) as usize] as char);
            bits -= 5;
        }
    }
    if bits > 0 {
        out.push(A[((buf << (5 - bits)) & 31) as usize] as char);
    }
    out
}

const RECOVERY_ALPHABET: &[u8] = b"23456789ABCDEFGHJKLMNPQRSTUVWXYZ";

/// Ten recovery codes, `XXXXX-XXXXX` (50 random bits each).
pub fn new_recovery_codes() -> Vec<String> {
    let mut rng = rand::rngs::OsRng;
    (0..RECOVERY_CODES)
        .map(|_| {
            let s: String = (0..10)
                .map(|_| RECOVERY_ALPHABET[rng.gen_range(0..RECOVERY_ALPHABET.len())] as char)
                .collect();
            format!("{}-{}", &s[..5], &s[5..])
        })
        .collect()
}

/// A typed code without the spaces and dashes people and apps put in it ("123 456" is "123456").
pub fn code_norm(s: &str) -> String {
    s.chars()
        .filter(|c| !c.is_whitespace() && *c != '-')
        .collect()
}

/// A typed recovery code in its stored form (upper case, no dash or spaces), or None when it cannot be one.
pub fn recovery_norm(s: &str) -> Option<String> {
    let n = code_norm(s).to_ascii_uppercase();
    (n.len() == 10 && n.bytes().all(|b| RECOVERY_ALPHABET.contains(&b))).then_some(n)
}

pub fn recovery_hash(person: &str, norm: &str) -> String {
    sha256_hex(format!("{person}:{norm}").as_bytes())
}

/// A person's name as stored and compared: trimmed, NFC.
pub fn norm_name(s: &str) -> String {
    s.trim().nfc().collect()
}

/// The longest person name; names use only what workspaces accept, so a relay name is the workspace name.
pub const MAX_NAME: usize = 40;

fn valid_name(s: &str) -> Res<String> {
    let n = norm_name(s);
    let len = n.chars().count();
    let ok_char = |c: char| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '@' | ' ' | '-');
    if len == 0 || len > MAX_NAME || !n.chars().all(ok_char) {
        return Err(invalid(
            "Use up to 40 letters A-Z, digits, spaces and . _ @ - for the name.",
        ));
    }
    Ok(n)
}

fn valid_email(v: &Value) -> Res<Option<String>> {
    match v {
        Value::Null => Ok(None),
        Value::String(s) if s.trim().is_empty() => Ok(None),
        Value::String(s) => {
            let s = s.trim();
            let ok = s.len() <= 254
                && s.contains('@')
                && !s.chars().any(|c| c.is_whitespace() || c.is_control());
            if ok {
                Ok(Some(s.to_string()))
            } else {
                Err(invalid(
                    "This e-mail address does not look right. Check it, or leave it empty.",
                ))
            }
        }
        _ => Err(invalid("`email` must be text.")),
    }
}

/// The person with this name (any case), if any.
pub fn person_by_name(c: &Connection, name: &str) -> rusqlite::Result<Option<String>> {
    let want = norm_name(name).to_lowercase();
    if want.is_empty() {
        return Ok(None);
    }
    let rows: Vec<(String, String)> = c
        .prepare("SELECT id,name FROM people")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<Result<_, _>>()?;
    Ok(rows
        .into_iter()
        .find(|(_, n)| n.to_lowercase() == want)
        .map(|(id, _)| id))
}

/// `owner` or `member` of this person on this workspace, if any.
pub fn right_of(c: &Connection, person: &str, ws: &str) -> rusqlite::Result<Option<String>> {
    c.query_row(
        "SELECT r.access FROM person_rights r JOIN people p ON p.id=r.person WHERE r.person=?1 AND r.workspace=?2",
        params![person, ws],
        |r| r.get(0),
    )
    .optional()
}

// ---------- failures and limits ----------

pub fn failures(c: &Connection, k: &str, window: i64) -> i64 {
    c.query_row(
        "SELECT COUNT(*) FROM signin_failures WHERE k=?1 AND at>?2",
        params![k, now() - window],
        |r| r.get(0),
    )
    .unwrap_or(0)
}

pub fn fail(c: &Connection, k: &str) {
    let _ = c.execute(
        "INSERT INTO signin_failures(k,at) VALUES(?1,?2)",
        params![k, now()],
    );
}

/// Counts one try before it is checked (the caller holds the database): the row's id, to take back when the
/// try was right.
pub fn reserve(c: &Connection, k: &str) -> Option<i64> {
    c.execute(
        "INSERT INTO signin_failures(k,at) VALUES(?1,?2)",
        params![k, now()],
    )
    .ok()
    .map(|_| c.last_insert_rowid())
}

pub fn unreserve(c: &Connection, row: Option<i64>) {
    if let Some(r) = row {
        let _ = c.execute("DELETE FROM signin_failures WHERE rowid=?1", [r]);
    }
}

pub fn clear_failures(c: &Connection, k: &str) {
    let _ = c.execute("DELETE FROM signin_failures WHERE k=?1", [k]);
}

/// The counter of a client address; an IPv6 address counts as its /64 (ORCH-4844).
pub fn addr_key(addr: &str) -> String {
    format!("a:{}", addr_group(addr))
}

/// Room for one more flow of `workspace` (`relay:app`, `relay:mac`: anyone can start these) under `max` open ones.
/// A full list never refuses the next person (ORCH-4844): it drops the oldest flow of the network that holds
/// the most, so a flood pushes out its own starts. A flow whose password was typed goes only when nothing else is left.
pub fn make_room(c: &Connection, workspace: &str, max: i64, t: i64) -> rusqlite::Result<()> {
    let open: i64 = c.query_row(
        "SELECT COUNT(*) FROM signin_flows WHERE workspace=?1 AND step!='done' AND expires_at>?2",
        params![workspace, t],
        |r| r.get(0),
    )?;
    if open < max {
        return Ok(());
    }
    c.execute(
        "DELETE FROM signin_flows WHERE id IN (
            SELECT id FROM signin_flows WHERE workspace=?1 AND step!='done' AND expires_at>?2
            ORDER BY step='code', COUNT(*) OVER (PARTITION BY site) DESC, created_at, rowid LIMIT ?3)",
        params![workspace, t, open - max + 1],
    )?;
    Ok(())
}

/// The counter of a typed name: the person's id when it is someone, else the name itself, so a name nobody has
/// waits after the same number of tries (same answer either way).
pub fn person_key(person: Option<&str>, typed: &str) -> String {
    match person {
        Some(p) => format!("p:{p}"),
        None => format!("n:{}", norm_name(typed).to_lowercase()),
    }
}

/// The counter of a person's second step (authenticator or recovery code). Kept apart from the password
/// counter: a right password never clears it, so knowing the password does not buy more code guesses.
pub fn code_key(person: &str) -> String {
    format!("c:{person}")
}

/// The counter of a person's password tries from one browser that signed them in before (see `KNOWN_SECS`).
pub fn browser_key(person: &str, browser_hash: &str) -> String {
    format!("b:{person}:{browser_hash}")
}

/// Did this browser (the hash of its known-browser cookie) sign this person in before?
pub fn known_browser(c: &Connection, browser_hash: &str, person: &str) -> bool {
    c.query_row(
        "SELECT 1 FROM signin_known WHERE hash=?1 AND person=?2 AND expires_at>=?3",
        params![browser_hash, person, now()],
        |_| Ok(()),
    )
    .is_ok()
}

/// Remember the browser after a full sign-in: a new cookie value every time (the people the old value knew are
/// copied over to it), so a value set from outside is never kept for long. The old value still works for
/// `FLOW_SECS`, in case the answer that carried the new one never reached the browser.
pub fn remember_browser(c: &Connection, old_hash: Option<&str>, new_hash: &str, person: &str) {
    if let Some(old) = old_hash {
        let t = now();
        let _ = c.execute(
            "INSERT OR IGNORE INTO signin_known(hash,person,expires_at)
             SELECT ?2,person,expires_at FROM signin_known WHERE hash=?1 AND expires_at>=?3",
            params![old, new_hash, t],
        );
        let _ = c.execute(
            "UPDATE signin_known SET expires_at=MIN(expires_at,?2) WHERE hash=?1",
            params![old, t + FLOW_SECS],
        );
    }
    let _ = c.execute(
        "INSERT OR REPLACE INTO signin_known(hash,person,expires_at) VALUES(?1,?2,?3)",
        params![new_hash, person, now() + KNOWN_SECS],
    );
}

pub fn addr_blocked(c: &Connection, addr: &str) -> bool {
    failures(c, &addr_key(addr), ADDR_FAIL_SECS) >= ADDR_FAIL_MAX
}

pub fn person_blocked(c: &Connection, k: &str) -> bool {
    failures(c, k, PERSON_WRONG_SECS) >= PERSON_WRONG_MAX
}

// ---------- authenticator ----------

fn totp_aad(person: &str) -> String {
    format!("signin-totp:{person}")
}

pub fn seal_totp(key: &Key, person: &str, secret: &[u8]) -> Vec<u8> {
    crypto::seal(key, &totp_aad(person), secret)
}

pub fn open_totp(key: &Key, person: &str, blob: &[u8]) -> Option<Vec<u8>> {
    crypto::open(key, &totp_aad(person), blob)
}

/// The authenticator code or a recovery code of `person`; on a match the code is used up (TOTP: its step is kept,
/// recovery: marked used). Returns whether it matched.
pub fn check_second(
    c: &Connection,
    key: &Key,
    person: &str,
    typed: &str,
) -> rusqlite::Result<bool> {
    let typed = &code_norm(typed);
    if typed.len() == 6 && typed.bytes().all(|b| b.is_ascii_digit()) {
        let row: Option<(Option<Vec<u8>>, i64)> = c
            .query_row(
                "SELECT totp,totp_step FROM people WHERE id=?1",
                [person],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?;
        let Some((Some(blob), last)) = row else {
            return Ok(false);
        };
        let Some(secret) = open_totp(key, person, &blob) else {
            return Ok(false);
        };
        if let Some(step) = totp_check(&secret, typed, now(), last) {
            // only a newer step: two tries racing on one code cannot both win
            let n = c.execute(
                "UPDATE people SET totp_step=?2 WHERE id=?1 AND totp_step<?2",
                params![person, step],
            )?;
            return Ok(n == 1);
        }
        return Ok(false);
    }
    let Some(norm) = recovery_norm(typed) else {
        return Ok(false);
    };
    let n = c.execute(
        "UPDATE person_recovery SET used_at=?3 WHERE person=?1 AND hash=?2 AND used_at IS NULL",
        params![person, recovery_hash(person, &norm), now()],
    )?;
    Ok(n == 1)
}

// ---------- passwords (argon2id; run off the async threads) ----------

pub fn hash_password(pw: &str) -> Result<String, String> {
    use argon2::password_hash::{PasswordHasher, SaltString};
    let salt = SaltString::generate(&mut rand::rngs::OsRng);
    argon2::Argon2::default()
        .hash_password(pw.as_bytes(), &salt)
        .map(|h| h.to_string())
        .map_err(|e| e.to_string())
}

/// A hash nobody's password matches, so an unknown name costs the same work as a known one.
fn dummy_hash() -> &'static str {
    static H: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    H.get_or_init(|| hash_password(&rand_token("", 24)).expect("argon2"))
}

/// Password hashing at once is bounded (argon2 takes memory per check).
static ARGON: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(4);

/// Runs `f` (an argon2 hash or check) off the async threads, at most four at once.
pub async fn argon_blocking<R: Send + 'static>(
    f: impl FnOnce() -> R + Send + 'static,
) -> Option<R> {
    let _permit = ARGON.acquire().await.ok()?;
    tokio::task::spawn_blocking(f).await.ok()
}

pub fn verify_password(hash: Option<&str>, pw: &str) -> bool {
    use argon2::password_hash::{PasswordHash, PasswordVerifier};
    let (h, real) = match hash {
        Some(h) => (h, true),
        None => (dummy_hash(), false),
    };
    let Ok(parsed) = PasswordHash::new(h) else {
        return false;
    };
    let ok = argon2::Argon2::default()
        .verify_password(pw.as_bytes(), &parsed)
        .is_ok();
    ok && real
}

pub async fn verify_password_async(hash: Option<String>, pw: String) -> bool {
    argon_blocking(move || verify_password(hash.as_deref(), &pw))
        .await
        .unwrap_or(false)
}

// ---------- flows ----------

pub struct Flow {
    pub id: String,
    pub workspace: String,
    pub state: String,
    pub return_to: String,
    pub step: String,
    pub browser_hash: Option<String>,
    pub person: Option<String>,
    pub amr: Vec<String>,
}

/// An open flow (not ended, not finished).
pub fn open_flow(c: &Connection, id: &str) -> rusqlite::Result<Option<Flow>> {
    if !valid_id(id, "sf_", 24) {
        return Ok(None);
    }
    c.query_row(
        "SELECT id,workspace,state,return_to,step,browser_hash,person,amr FROM signin_flows
         WHERE id=?1 AND expires_at>?2 AND step!='done'",
        params![id, now()],
        |r| {
            let amr: Option<String> = r.get(7)?;
            Ok(Flow {
                id: r.get(0)?,
                workspace: r.get(1)?,
                state: r.get(2)?,
                return_to: r.get(3)?,
                step: r.get(4)?,
                browser_hash: r.get(5)?,
                person: r.get(6)?,
                amr: amr
                    .and_then(|a| serde_json::from_str(&a).ok())
                    .unwrap_or_default(),
            })
        },
    )
    .optional()
}

/// Whether this sign-in (open, ended or finished) is the web app's own.
pub fn is_app_flow(c: &Connection, id: &str) -> bool {
    c.query_row(
        "SELECT workspace=?2 FROM signin_flows WHERE id=?1",
        [id, crate::webapp::APP_FLOW],
        |r| r.get(0),
    )
    .unwrap_or(false)
}

/// The end of a sign-in: the person has the right, a one-time code is made, the flow is done. Returns the
/// address to send the browser to, or the line to show when the person has no right on this workspace.
pub fn finish(
    c: &Connection,
    flow: &Flow,
    person: &str,
    amr: &[String],
) -> Res<Result<String, String>> {
    let done = c.execute(
        "UPDATE signin_flows SET step='done' WHERE id=?1 AND step!='done'",
        [&flow.id],
    )?;
    if done != 1 {
        return Ok(Err(
            "This sign-in has ended. Go back to your workspace and choose Sign in again.".into(),
        ));
    }
    if flow.workspace != crate::webapp::APP_FLOW
        && flow.workspace != crate::mac::MAC_FLOW
        && flow.workspace != crate::phonesignin::PHONE_FLOW
        && right_of(c, person, &flow.workspace)?.is_none()
    {
        let ws = store::ws_name(c, &flow.workspace).unwrap_or_else(|| "this workspace".into());
        return Ok(Err(format!(
            "You have no access to {ws}. Ask your relay admin to give you access."
        )));
    }
    let (nonce, challenge): (String, String) = c.query_row(
        "SELECT nonce,challenge FROM signin_flows WHERE id=?1",
        [&flow.id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let code = rand_token("sc_", 32);
    c.execute(
        "INSERT INTO signin_codes(hash,flow,workspace,person,amr,nonce,challenge,expires_at) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
        params![token_hash(&code), flow.id, flow.workspace, person, serde_json::to_string(amr).unwrap(),
            nonce, challenge, now() + CODE_SECS],
    )?;
    Ok(Ok(format!(
        "{}?code={code}&state={}",
        flow.return_to, flow.state
    )))
}

fn token_chars(v: &Value, min: usize, max: usize) -> Option<String> {
    let s = v.as_str()?;
    (s.len() >= min
        && s.len() <= max
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_'))
    .then(|| s.to_string())
}

fn is_loopback_host(u: &url::Url) -> bool {
    match u.host() {
        Some(url::Host::Domain(d)) => d == "localhost",
        Some(url::Host::Ipv4(a)) => a == std::net::Ipv4Addr::LOCALHOST,
        Some(url::Host::Ipv6(a)) => a == std::net::Ipv6Addr::LOCALHOST,
        None => false,
    }
}

const NO_ADDRESS: &str = "The relay may not send people back to this address. On the relay admin page, open Workspaces, choose this workspace and add it to its Dashboard addresses (https only).";

/// `return_to` of a new flow: exactly `<origin>/signin/relay/back` (no query, fragment or user part, written the
/// way a browser would), where the origin is this computer (127.0.0.1, localhost, [::1]) or one of the
/// workspace's dashboard addresses.
pub fn check_return_to(c: &Connection, ws: &str, v: &Value) -> Res<String> {
    let Some(s) = v.as_str() else {
        return Err(invalid("`return_to` must be an address."));
    };
    let u = url::Url::parse(s).map_err(|_| invalid("`return_to` must be a full address."))?;
    if u.as_str() != s
        || u.path() != "/signin/relay/back"
        || u.query().is_some()
        || u.fragment().is_some()
        || !u.username().is_empty()
        || u.password().is_some()
        || !matches!(u.scheme(), "http" | "https")
    {
        return Err(no_address(NO_ADDRESS));
    }
    if is_loopback_host(&u) {
        return Ok(s.to_string());
    }
    if is_dashboard(c, ws, &u)? {
        return Ok(s.to_string());
    }
    Err(no_address(NO_ADDRESS))
}

/// The most dashboard addresses one workspace can have.
pub const MAX_DASHBOARDS: usize = 5;

/// The workspace's dashboard addresses, the main one first (ORCH-4461). A stored list that does not read counts
/// as none, so a damaged value never lets an address in.
pub fn dashboards(c: &Connection, ws: &str) -> rusqlite::Result<Vec<String>> {
    let row: Option<(Option<String>, Option<String>)> = c
        .query_row(
            "SELECT dashboard_url, dashboard_more FROM workspaces WHERE id=?1",
            [ws],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let Some((Some(main), more)) = row else {
        return Ok(vec![]);
    };
    let more: Vec<String> = more
        .and_then(|m| serde_json::from_str(&m).ok())
        .unwrap_or_default();
    Ok(std::iter::once(main).chain(more).collect())
}

/// Is this address (its origin, exactly, https only) one of the workspace's dashboard addresses?
pub fn is_dashboard(c: &Connection, ws: &str, u: &url::Url) -> rusqlite::Result<bool> {
    let origin = u.origin().ascii_serialization();
    Ok(u.scheme() == "https" && dashboards(c, ws)?.contains(&origin))
}

/// A dashboard address as stored: `https://host[:port]` only (no path, query, fragment or user part).
pub fn norm_dashboard(s: &str) -> Result<String, String> {
    let bad = "Use the dashboard's https address, like https://work.example.com (no path).";
    let u = url::Url::parse(s.trim()).map_err(|_| bad.to_string())?;
    if u.scheme() != "https"
        || u.host().is_none()
        || !matches!(u.path(), "" | "/")
        || u.query().is_some()
        || u.fragment().is_some()
        || !u.username().is_empty()
        || u.password().is_some()
    {
        return Err(bad.into());
    }
    Ok(u.origin().ascii_serialization())
}

// ---------- workspace API ----------

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/v1/signin/flows", post(create_flow))
        .route("/v1/signin/exchange", post(exchange))
        .route("/v1/signin/key", get(key))
        .route("/v1/signin/check", post(check))
        .route("/v1/signin/places", post(crate::places::workspace_places))
        .route(
            "/v1/signin/places/hidden",
            post(crate::places::workspace_hide),
        )
        .merge(crate::signin_pages::router())
}

async fn create_flow(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    let state = token_chars(&v["state"], 22, 128)
        .ok_or_else(|| invalid("`state` must be 22 to 128 of A-Z, a-z, 0-9, - and _."))?;
    let nonce = token_chars(&v["nonce"], 22, 128)
        .ok_or_else(|| invalid("`nonce` must be 22 to 128 of A-Z, a-z, 0-9, - and _."))?;
    let challenge = token_chars(&v["code_challenge"], 43, 43)
        .ok_or_else(|| invalid("`code_challenge` must be 43 base64url characters."))?;
    if v["code_challenge_method"] != "S256" {
        return Err(invalid("`code_challenge_method` must be S256."));
    }
    let return_to = check_return_to(&c, &ws, &v["return_to"])?;
    let t = now();
    purge(&c, t);
    let (hour, open): (i64, i64) = c.query_row(
        "SELECT COUNT(*), COALESCE(SUM(step!='done' AND expires_at>?3),0) FROM signin_flows WHERE workspace=?1 AND created_at>?2",
        params![ws, t - 3600, t],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    if hour >= FLOWS_PER_HOUR || open >= FLOWS_OPEN {
        return Err(limited(
            "Too many people started to sign in to this workspace. Try again in a few minutes.",
        ));
    }
    let id = rand_id("sf_", 24);
    c.execute(
        "INSERT INTO signin_flows(id,workspace,state,nonce,challenge,return_to,created_at,expires_at) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
        params![id, ws, state, nonce, challenge, return_to, t, t + FLOW_SECS],
    )?;
    Ok((
        StatusCode::CREATED,
        Json(
            json!({"flow": id, "url": format!("{}/signin/{id}", app.cfg.public_url),
            "expires": fmt_time(t + FLOW_SECS)}),
        ),
    ))
}

pub fn pkce_ok(verifier: &str, challenge: &str) -> bool {
    let shape = (43..=128).contains(&verifier.len())
        && verifier
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'.' | b'_' | b'~'));
    shape
        && ct_eq(
            &B64URL.encode(Sha256::digest(verifier.as_bytes())),
            challenge,
        )
}

async fn exchange(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    let (Some(code), Some(verifier)) = (v["code"].as_str(), v["code_verifier"].as_str()) else {
        return Err(invalid_grant());
    };
    // Spent on the first try, whatever goes wrong after.
    let row: Option<(String, String, String, String, String, i64)> = c
        .query_row(
            "DELETE FROM signin_codes WHERE hash=?1 RETURNING workspace,person,amr,nonce,challenge,expires_at",
            [token_hash(code)],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?)),
        )
        .optional()?;
    let Some((code_ws, person, amr, nonce, challenge, exp)) = row else {
        return Err(invalid_grant());
    };
    let t = now();
    if code_ws != ws || exp <= t || !pkce_ok(verifier, &challenge) {
        return Err(invalid_grant());
    }
    let Some(right) = right_of(&c, &person, &ws)? else {
        return Err(invalid_grant());
    };
    let (name, gen): (String, i64) =
        c.query_row("SELECT name,gen FROM people WHERE id=?1", [&person], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })?;
    let amr: Vec<String> = serde_json::from_str(&amr).unwrap_or_default();
    let text = ticket_text(
        &app.cfg.public_url,
        &ws,
        &person,
        &name,
        &right,
        &nonce,
        t,
        &amr,
        gen,
    );
    let sk = handover_key(&app.key);
    let sig = sk.sign(text.as_bytes());
    // ORCH-4249: names this sign-in for `places` (the switcher's list), only while it stays live
    let handover = crate::places::new_handover(&c, &ws, &person, gen)?;
    Ok(Json(
        json!({"ticket": text, "sig": B64URL.encode(sig.to_bytes()),
        "key": B64URL.encode(sk.verifying_key().to_bytes()), "handover": handover}),
    ))
}

async fn key(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    auth::workspace(&c, &h)?;
    Ok(Json(
        json!({"alg": "ed25519", "public_key": public_key_b64(&app.key)}),
    ))
}

async fn check(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let ws = auth::workspace(&c, &h)?;
    let Some(list) = v["people"]
        .as_array()
        .filter(|a| !a.is_empty() && a.len() <= 50)
    else {
        return Err(invalid("`people` must be a list of 1 to 50 person ids."));
    };
    let mut out = Map::new();
    for p in list {
        let Some(id) = p.as_str().filter(|s| valid_id(s, "rp_", 16)) else {
            return Err(invalid(
                "Each entry of `people` must be a person id (rp_…).",
            ));
        };
        let row: Option<(String, String, i64)> = c
            .query_row(
                "SELECT p.name, r.access, p.gen FROM people p JOIN person_rights r ON r.person=p.id WHERE p.id=?1 AND r.workspace=?2",
                params![id, ws],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .optional()?;
        out.insert(
            id.to_string(),
            row.map_or(
                Value::Null,
                |(n, r, g)| json!({"name": n, "right": r, "gen": g}),
            ),
        );
    }
    Ok(Json(json!({ "people": out })))
}

// ---------- admin API ----------

/// Sign out every web-app browser of a person (Reset, removal, "Phones and browsers" off).
fn end_web_devices(c: &Connection, key: &Key, person: &str) -> Res<()> {
    let devs: Vec<String> = c
        .prepare("SELECT id FROM phones WHERE kind='web' AND person_id=?1")?
        .query_map([person], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    for d in devs {
        crate::webapp::end_device(c, &d, Some(key))?;
    }
    Ok(())
}

pub fn admin_router() -> Router<AppState> {
    Router::new()
        .route("/admin/api/people", get(list_people).post(add_person))
        .route(
            "/admin/api/people/:id",
            get(get_person).patch(edit_person).delete(del_person),
        )
        .route("/admin/api/people/:id/reset", post(reset_person))
        .route("/admin/api/phones/:id/person", put(phone_person))
        .route("/admin/api/workspaces/:id/dashboard", put(put_dashboard))
        .route("/admin/api/signin/providers", get(list_providers))
}

pub fn person_json(c: &Connection, id: &str) -> Res<Value> {
    let row: Option<(String, Option<String>, i64, bool, bool)> = c
        .query_row(
            "SELECT name,email,created_at,pw_hash IS NOT NULL AND totp IS NOT NULL,devices<>0 FROM people WHERE id=?1",
            [id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
        )
        .optional()?;
    let Some((name, email, created, set_up, devices)) = row else {
        return Err(not_found("No such person."));
    };
    let mut ws = Map::new();
    for r in c
        .prepare(
            "SELECT r.workspace,r.access FROM person_rights r JOIN workspaces w ON w.id=r.workspace
             WHERE r.person=?1 ORDER BY w.name",
        )?
        .query_map([id], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
        })?
    {
        let (w, a) = r?;
        ws.insert(w, a.into());
    }
    let links: Vec<Value> = c
        .prepare("SELECT provider,issuer FROM person_links WHERE person=?1 ORDER BY created_at")?
        .query_map([id], |r| {
            Ok(json!({"provider": r.get::<_, String>(0)?, "issuer": r.get::<_, String>(1)?}))
        })?
        .collect::<Result<_, _>>()?;
    let phones: Vec<String> = c
        .prepare(
            "SELECT id FROM phones WHERE person_id=?1 AND kind NOT IN ('web','computer') ORDER BY created_at, id",
        )?
        .query_map([id], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    // the browsers the person is signed in with in the web app (ORCH-4140)
    let browsers = crate::webapp::browsers_of(c, id)?;
    // the person's Macs and the Macs the admin blocked (ORCH-4450)
    let (macs, mac_blocks) = crate::mac::macs_of(None, c, id)?; // online from the stream's last_seen
    Ok(
        json!({"id": id, "name": name, "email": email, "created": fmt_time(created), "set_up": set_up,
        "workspaces": ws, "links": links, "phones": phones, "browsers": browsers, "devices": devices,
        "macs": macs, "mac_blocks": mac_blocks}),
    )
}

fn parse_rights(c: &Connection, v: &Value) -> Res<Vec<(String, String)>> {
    let Some(o) = v.as_object() else {
        return Err(invalid(
            "`workspaces` must be a map of workspace id to owner or member.",
        ));
    };
    let mut out = vec![];
    for (w, r) in o {
        let r = r.as_str().unwrap_or("");
        if !matches!(r, "owner" | "member") {
            return Err(invalid("Each workspace right is owner or member."));
        }
        let ok: bool = c.query_row("SELECT COUNT(*)>0 FROM workspaces WHERE id=?1", [w], |r| {
            r.get(0)
        })?;
        if !ok {
            return Err(invalid("No such workspace."));
        }
        out.push((w.clone(), r.to_string()));
    }
    Ok(out)
}

fn set_rights(c: &Connection, id: &str, rights: &[(String, String)]) -> rusqlite::Result<()> {
    c.execute("DELETE FROM person_rights WHERE person=?1", [id])?;
    for (w, r) in rights {
        c.execute(
            "INSERT INTO person_rights(person,workspace,access) VALUES(?1,?2,?3)",
            params![id, w, r],
        )?;
    }
    crate::places::tidy_hidden(c, id)
}

fn name_taken(c: &Connection, name: &str, except: Option<&str>) -> rusqlite::Result<bool> {
    Ok(person_by_name(c, name)?.is_some_and(|id| Some(id.as_str()) != except))
}

const NAME_TAKEN: &str = "Someone here already has this name. Use another one.";

/// A new setup link (24 h): the token is shown once and stored only as its hash.
fn new_setup(app: &AppState, c: &Connection, id: &str) -> rusqlite::Result<String> {
    let token = rand_token("ss_", 32);
    c.execute(
        "UPDATE people SET setup_hash=?2, setup_exp=?3 WHERE id=?1",
        params![id, token_hash(&token), now() + SETUP_SECS],
    )?;
    Ok(format!("{}/signin/setup#{token}", app.cfg.public_url))
}

/// One page of an admin list (ORCH-3440): `limit` 1-100 (asked for, else the whole list), `offset` from 0.
pub fn page_of(q: &HashMap<String, String>) -> Option<(i64, i64)> {
    let limit = q.get("limit")?.parse::<i64>().unwrap_or(15).clamp(1, 100);
    let offset = q
        .get("offset")
        .and_then(|v| v.parse::<i64>().ok())
        .unwrap_or(0)
        .clamp(0, i64::MAX / 2);
    Some((limit, offset))
}

/// Lower case for every letter, not only A-Z (SQLite's own `LIKE` folds ASCII only): `Ärger` and `ärger` match.
pub fn fold(s: &str) -> String {
    s.to_lowercase()
}

/// Adds the SQL function `fold(text)` to a connection, used by the People search (ORCH-3482).
pub fn register_fold(c: &Connection) -> rusqlite::Result<()> {
    use rusqlite::functions::FunctionFlags;
    c.create_scalar_function(
        "fold",
        1,
        FunctionFlags::SQLITE_UTF8 | FunctionFlags::SQLITE_DETERMINISTIC,
        |ctx| Ok(fold(&ctx.get::<Option<String>>(0)?.unwrap_or_default())),
    )
}

/// A search word for `LIKE … ESCAPE '\'`: the person's own `%`, `_` and `\` match only themselves.
pub fn like_word(q: &str) -> String {
    let t: String = fold(q.trim()).chars().take(100).collect();
    let mut out = String::from("%");
    for ch in t.chars() {
        if matches!(ch, '%' | '_' | '\\') {
            out.push('\\');
        }
        out.push(ch);
    }
    out.push('%');
    out
}

/// The admin People list. Without `limit` it is every person (the old answer, a list). With `limit` it is one
/// page, searched and filtered by the relay (ORCH-3440): `q` (name or e-mail), `state` (`set_up` | `waiting`),
/// `ws` (people who can open that workspace), `offset`; answer `{items, total, offset, limit, counts}` with
/// `counts` = `{all, set_up, waiting}` under the same `q` and `ws`.
async fn list_people(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    let Some((limit, offset)) = page_of(&q) else {
        let ids: Vec<String> = c
            .prepare("SELECT id FROM people ORDER BY name COLLATE NOCASE")?
            .query_map([], |r| r.get(0))?
            .collect::<Result<_, _>>()?;
        let out: Vec<Value> = ids
            .iter()
            .map(|id| person_json(&c, id))
            .collect::<Res<_>>()?;
        return Ok(Json(Value::Array(out)));
    };
    let mut wh = String::from(" WHERE 1=1");
    let mut args: Vec<String> = vec![];
    if let Some(t) = q.get("q").map(|t| t.trim()).filter(|t| !t.is_empty()) {
        args.push(like_word(t));
        wh += &format!(
            " AND (fold(p.name) LIKE ?{n} ESCAPE '\\' OR fold(p.email) LIKE ?{n} ESCAPE '\\')",
            n = args.len()
        );
    }
    if let Some(w) = q.get("ws").filter(|w| !w.is_empty()) {
        args.push(w.clone());
        wh += &format!(
            " AND EXISTS(SELECT 1 FROM person_rights r WHERE r.person=p.id AND r.workspace=?{})",
            args.len()
        );
    }
    const SET_UP: &str = "(p.pw_hash IS NOT NULL AND p.totp IS NOT NULL)";
    let (all, set_up): (i64, i64) = c.query_row(
        &format!("SELECT COUNT(*), IFNULL(SUM({SET_UP}),0) FROM people p{wh}"),
        params_from_iter(args.iter()),
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let (state, total) = match q.get("state").map(String::as_str) {
        Some("set_up") => (format!(" AND {SET_UP}"), set_up),
        Some("waiting") => (format!(" AND NOT {SET_UP}"), all - set_up),
        _ => (String::new(), all),
    };
    let ids: Vec<String> = c
        .prepare(&format!(
            "SELECT p.id FROM people p{wh}{state} ORDER BY p.name COLLATE NOCASE, p.id LIMIT {limit} OFFSET {offset}"
        ))?
        .query_map(params_from_iter(args.iter()), |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    let items: Vec<Value> = ids
        .iter()
        .map(|id| person_json(&c, id))
        .collect::<Res<_>>()?;
    Ok(Json(
        json!({"items": items, "total": total, "offset": offset, "limit": limit,
        "counts": {"all": all, "set_up": set_up, "waiting": all - set_up}}),
    ))
}

async fn get_person(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    Ok(Json(person_json(&c, &id)?))
}

async fn add_person(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    auth::admin(&app, &h)?;
    let v = parse_body(&body)?;
    let name = valid_name(v["name"].as_str().unwrap_or(""))?;
    let email = valid_email(&v["email"])?;
    let mut c = app.db.lock().unwrap();
    let rights = if v["workspaces"].is_null() {
        vec![]
    } else {
        parse_rights(&c, &v["workspaces"])?
    };
    if name_taken(&c, &name, None)? {
        return Err(conflict(NAME_TAKEN));
    }
    let id = rand_id("rp_", 16);
    let tx = c.transaction()?;
    tx.execute(
        "INSERT INTO people(id,name,email,created_at) VALUES(?1,?2,?3,?4)",
        params![id, name, email, now()],
    )?;
    set_rights(&tx, &id, &rights)?;
    let url = new_setup(&app, &tx, &id)?;
    tx.commit()?;
    let mut p = person_json(&c, &id)?;
    p["setup_url"] = url.into();
    Ok((StatusCode::CREATED, Json(p)))
}

async fn edit_person(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let v = parse_body(&body)?;
    let mut c = app.db.lock().unwrap();
    person_json(&c, &id)?;
    let name = match v.get("name") {
        Some(n) => Some(valid_name(n.as_str().unwrap_or(""))?),
        None => None,
    };
    let email = match v.get("email") {
        Some(e) => Some(valid_email(e)?),
        None => None,
    };
    let rights = match v.get("workspaces") {
        Some(w) => Some(parse_rights(&c, w)?),
        None => None,
    };
    // ORCH-4504: the "Phones and browsers" switch
    let devices = match v.get("devices") {
        None => None,
        Some(Value::Bool(b)) => Some(*b),
        Some(_) => return Err(invalid("`devices` must be true or false.")),
    };
    if let Some(n) = &name {
        if name_taken(&c, n, Some(&id))? {
            return Err(conflict(NAME_TAKEN));
        }
    }
    let tx = c.transaction()?;
    if let Some(n) = name {
        tx.execute("UPDATE people SET name=?2 WHERE id=?1", params![id, n])?;
    }
    if let Some(e) = email {
        tx.execute("UPDATE people SET email=?2 WHERE id=?1", params![id, e])?;
    }
    if let Some(r) = rights {
        set_rights(&tx, &id, &r)?;
    }
    // only a real change writes the history line
    let devices = match devices {
        Some(d) => {
            let was: bool =
                tx.query_row("SELECT devices<>0 FROM people WHERE id=?1", [&id], |r| {
                    r.get(0)
                })?;
            (was != d).then_some(d)
        }
        None => None,
    };
    if let Some(d) = devices {
        tx.execute(
            "UPDATE people SET devices=?2 WHERE id=?1",
            params![id, d as i64],
        )?;
        let pname: String =
            tx.query_row("SELECT name FROM people WHERE id=?1", [&id], |r| r.get(0))?;
        crate::webapp::history(
            &tx,
            "person_devices",
            &pname,
            &format!(
                "Phones and browsers {} for {pname}",
                if d { "turned on" } else { "turned off" }
            ),
        );
        // off signs every browser of the person out; on again asks for a new sign-in (ORCH-4842)
        if !d {
            end_web_devices(&tx, &app.key, &id)?;
        }
    }
    // the web app and phone reach follow the rights at once, in the same transaction (ORCH-4140, ORCH-4504)
    crate::webapp::sync(&tx, &app.key)?;
    tx.commit()?;
    app.notify.notify_waiters();
    Ok(Json(person_json(&c, &id)?))
}

async fn reset_person(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let mut c = app.db.lock().unwrap();
    person_json(&c, &id)?;
    let tx = c.transaction()?;
    tx.execute(
        "UPDATE people SET pw_hash=NULL, totp=NULL, totp_pending=NULL, totp_step=0, link_hash=NULL, link_exp=NULL, gen=gen+1 WHERE id=?1",
        [&id],
    )?;
    tx.execute("DELETE FROM person_recovery WHERE person=?1", [&id])?;
    tx.execute("DELETE FROM signin_known WHERE person=?1", [&id])?;
    // a linked outside account is a way in too (with second_factor even alone): it ends with
    // the rest, and the person links it again from the new setup link
    tx.execute("DELETE FROM person_links WHERE person=?1", [&id])?;
    // a sign-in in progress or a code not yet exchanged ends too
    tx.execute("DELETE FROM signin_codes WHERE person=?1", [&id])?;
    tx.execute(
        "UPDATE signin_flows SET step='done' WHERE person=?1 AND step!='done'",
        [&id],
    )?;
    // ORCH-6954: phones that signed in with the account end with it (phones the admin paired stay)
    let signed: Vec<String> = tx
        .prepare("SELECT id FROM phones WHERE person_id=?1 AND signed_in_gen IS NOT NULL")?
        .query_map([&id], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    let mut lost = vec![];
    for phone in &signed {
        lost.extend(crate::idle::remove_phone(&tx, phone)?);
    }
    store::bump_and_hint(&tx, &app.key, &lost)?;
    let url = new_setup(&app, &tx, &id)?;
    tx.commit()?;
    // a Reset signs every browser of the person out (ORCH-4140)
    end_web_devices(&c, &app.key, &id)?;
    app.notify.notify_waiters();
    crate::places::end_handovers(&c, &id);
    let mut p = person_json(&c, &id)?;
    p["setup_url"] = url.into();
    Ok(Json(p))
}

async fn del_person(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<StatusCode> {
    auth::admin(&app, &h)?;
    let mut c = app.db.lock().unwrap();
    person_json(&c, &id)?;
    // their browsers in the web app end with them (ORCH-4140)
    end_web_devices(&c, &app.key, &id)?;
    crate::places::end_handovers(&c, &id);
    let phones: Vec<String> = c
        .prepare("SELECT id FROM phones WHERE person_id=?1")?
        .query_map([&id], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    let tx = c.transaction()?;
    for t in [
        "DELETE FROM people WHERE id=?1",
        "DELETE FROM person_rights WHERE person=?1",
        "DELETE FROM person_hidden WHERE person=?1",
        "DELETE FROM person_links WHERE person=?1",
        "DELETE FROM person_recovery WHERE person=?1",
        "DELETE FROM signin_known WHERE person=?1",
        "DELETE FROM signin_codes WHERE person=?1",
        "DELETE FROM person_devices WHERE person=?1",
        "UPDATE signin_flows SET step='done' WHERE person=?1 AND step!='done'",
    ] {
        tx.execute(t, [&id])?;
    }
    // ORCH-4504: a phone always belongs to a person, so their phones go with them (as Remove phone does)
    let mut touched = vec![];
    for p in &phones {
        crate::idle::remember_removed(&tx, p, "admin", None);
        touched.extend(crate::idle::remove_phone(&tx, p)?);
    }
    touched.sort();
    touched.dedup();
    if !touched.is_empty() {
        store::bump_and_hint(&tx, &app.key, &touched)?;
    }
    tx.commit()?;
    crate::webapp::sync(&c, &app.key)?;
    drop(c);
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

/// The phone or browser as the admin page lists it, with the person it belongs to.
pub fn phone_item(c: &Connection, id: &str) -> Res<Value> {
    let p = c
        .query_row(
            "SELECT id,name,workspaces,token_hash IS NOT NULL,last_seen,kind,orch_version,person_id FROM phones WHERE id=?1",
            [id],
            |r| {
                let last: Option<i64> = r.get(4)?;
                Ok(json!({"id": r.get::<_, String>(0)?, "name": r.get::<_, String>(1)?, "kind": r.get::<_, String>(5)?,
                    "workspaces": store::parse_ws_list(&r.get::<_, String>(2)?), "paired": r.get::<_, bool>(3)?,
                    "online": store::online(last), "last_seen": last.map(fmt_time),
                    "orch_version": r.get::<_, Option<String>>(6)?, "person": r.get::<_, Option<String>>(7)?}))
            },
        )
        .optional()?;
    p.ok_or_else(|| not_found("No such phone."))
}

/// Adds `person` (the id it belongs to, or null) to an admin phone item.
pub fn add_phone_person(c: &Connection, item: &mut Value) {
    let id = item["id"].as_str().unwrap_or_default().to_string();
    let p: Option<String> = c
        .query_row("SELECT person_id FROM phones WHERE id=?1", [id], |r| {
            r.get(0)
        })
        .optional()
        .ok()
        .flatten()
        .flatten();
    item["person"] = p.into();
}

/// Adds `dashboard_url` (the main one) and `dashboard_urls` (all, the main one first) to an admin workspace item.
pub fn add_dashboard(c: &Connection, item: &mut Value) {
    let id = item["id"].as_str().unwrap_or_default().to_string();
    let all = dashboards(c, &id).unwrap_or_default();
    item["dashboard_url"] = all.first().cloned().into();
    item["dashboard_urls"] = all.into();
}

async fn phone_person(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    phone_item(&c, &id)?;
    // ORCH-4504: a phone belongs to one person for good: it is not moved to another person (it would keep the old
    // person's mutes, settings and push); it is removed and paired anew with a code for the new person.
    let (kind, now_person): (String, Option<String>) = c.query_row(
        "SELECT kind, person_id FROM phones WHERE id=?1",
        [&id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    if kind == "web" {
        return Err(invalid(
            "A browser belongs to the person who signed in with it.",
        ));
    }
    let person = match &v["person"] {
        Value::Null => return Err(invalid("A phone always belongs to a person.")),
        Value::String(p) if now_person.as_deref().is_some_and(|n| n != p) => {
            return Err(invalid(
                "This phone belongs to someone else. Remove it; this person signs in on their phone themselves.",
            ))
        }
        Value::String(p) => {
            let ok: bool = c.query_row("SELECT COUNT(*)>0 FROM people WHERE id=?1", [p], |r| {
                r.get(0)
            })?;
            if !ok {
                return Err(invalid("No such person."));
            }
            Some(p.clone())
        }
        _ => return Err(invalid("`person` must be a person id or null.")),
    };
    c.execute(
        "UPDATE phones SET person_id=?2 WHERE id=?1",
        params![id, person],
    )?;
    // an old browser link tied to a person reaches only what the person may (ORCH-4140)
    crate::webapp::sync(&c, &app.key)?;
    Ok(Json(phone_item(&c, &id)?))
}

async fn put_dashboard(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let v = parse_body(&body)?;
    let one = |v: &Value| match v {
        Value::String(s) => norm_dashboard(s).map_err(invalid),
        _ => Err(invalid("Each address must be an https address.")),
    };
    let mut urls: Vec<String> = vec![];
    match (v.get("url"), v.get("urls")) {
        (Some(_), Some(_)) => return Err(invalid("Send either `url` or `urls`, not both.")),
        (_, Some(Value::Array(a))) => {
            for x in a {
                let u = one(x)?;
                if !urls.contains(&u) {
                    urls.push(u);
                }
            }
        }
        (_, Some(_)) => return Err(invalid("`urls` must be a list of https addresses.")),
        (Some(Value::String(s)), _) if s.trim().is_empty() => {}
        (Some(Value::Null) | None, _) => {}
        (Some(x), _) => urls.push(one(x)?),
    }
    if urls.len() > MAX_DASHBOARDS {
        return Err(invalid(format!(
            "A workspace can have at most {MAX_DASHBOARDS} dashboard addresses."
        )));
    }
    let more = (urls.len() > 1).then(|| json!(urls[1..]).to_string());
    let c = app.db.lock().unwrap();
    let n = c.execute(
        "UPDATE workspaces SET dashboard_url=?2, dashboard_more=?3 WHERE id=?1",
        params![id, urls.first(), more],
    )?;
    if n == 0 {
        return Err(not_found("No such workspace."));
    }
    let mut card = c.query_row(
        &format!("SELECT {} FROM workspaces WHERE id=?1", store::WS_CARD_COLS),
        [&id],
        store::ws_card,
    )?;
    add_dashboard(&c, &mut card);
    Ok(Json(card))
}

async fn list_providers(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let out: Vec<Value> = crate::signin_oidc::providers(&app.cfg)
        .into_iter()
        .map(|p| json!({"id": p.id, "name": p.name, "issuer": p.issuer, "second_factor": p.second_factor}))
        .collect();
    Ok(Json(Value::Array(out)))
}

/// The authenticator secret a setup link shows to one browser tab (ORCH-5154). The tab sends a random `mark` it
/// keeps to itself, so a reload gets the same key again, while anyone else who opens the link gets another one and
/// never learns the key the person finishes with. Derived from the master key, the link and the mark, so nothing
/// new is stored. Without a mark (16 random bytes as hex) the secret is a new one, as before.
pub fn setup_totp_secret(master: &Key, link: &str, mark: &str) -> Vec<u8> {
    if mark.len() != 32 || !mark.bytes().all(|b| b.is_ascii_hexdigit()) {
        return new_totp_secret();
    }
    let mut h = <Hmac<Sha256> as Mac>::new_from_slice(master).expect("HMAC takes any key length");
    for part in ["orch-relay setup totp v1", link, mark] {
        h.update(part.as_bytes());
        h.update(&[0]);
    }
    h.finalize().into_bytes()[..20].to_vec()
}

/// 20 random bytes: a new authenticator secret.
pub fn new_totp_secret() -> Vec<u8> {
    let mut s = vec![0u8; 20];
    rand::rngs::OsRng.fill_bytes(&mut s);
    s
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::response::IntoResponse;

    #[test]
    fn totp_matches_the_rfc_6238_vectors() {
        // RFC 6238 appendix B, SHA-1 seed "12345678901234567890", 8 digits
        let k = b"12345678901234567890";
        for (t, want) in [
            (59u64, "94287082"),
            (1111111109, "07081804"),
            (1111111111, "14050471"),
            (1234567890, "89005924"),
            (2000000000, "69279037"),
            (20000000000, "65353130"),
        ] {
            assert_eq!(totp(k, t / 30, 8), want, "t={t}");
        }
        assert_eq!(totp(k, 1, 6), "287082");
    }

    #[test]
    fn totp_check_takes_one_step_either_side_and_never_an_old_step() {
        let k = b"12345678901234567890";
        let now = 1_111_111_111i64;
        let cur = now / 30;
        assert_eq!(totp_check(k, &totp(k, cur as u64, 6), now, 0), Some(cur));
        assert_eq!(
            totp_check(k, &totp(k, (cur - 1) as u64, 6), now, 0),
            Some(cur - 1)
        );
        assert_eq!(
            totp_check(k, &totp(k, (cur + 1) as u64, 6), now, 0),
            Some(cur + 1)
        );
        assert_eq!(totp_check(k, &totp(k, (cur - 2) as u64, 6), now, 0), None);
        assert_eq!(
            totp_check(k, &totp(k, cur as u64, 6), now, cur),
            None,
            "replay"
        );
        assert_eq!(totp_check(k, "12345", now, 0), None);
    }

    #[test]
    fn signin_key_is_stable_for_a_master_key() {
        let a = handover_key(&[7u8; 32]);
        let b = handover_key(&[7u8; 32]);
        assert_eq!(a.to_bytes(), b.to_bytes());
        assert_ne!(a.to_bytes(), handover_key(&[8u8; 32]).to_bytes());
        // pinned: SHA-256("orch-relay signin v1" ‖ 32×0x07) as the Ed25519 seed
        let seed: [u8; 32] = Sha256::new()
            .chain_update(b"orch-relay signin v1")
            .chain_update([7u8; 32])
            .finalize()
            .into();
        assert_eq!(a.to_bytes(), seed);
    }

    #[test]
    fn base32_matches_rfc_4648() {
        assert_eq!(base32(b""), "");
        assert_eq!(base32(b"f"), "MY");
        assert_eq!(base32(b"foobar"), "MZXW6YTBOI");
        assert_eq!(base32(&[0u8; 20]).len(), 32);
    }

    #[test]
    fn ticket_keeps_the_contract_order() {
        let t = ticket_text(
            "https://relay.test",
            "ws_a",
            "rp_b",
            "Anna \"A\"",
            "owner",
            "n",
            100,
            &["pwd".into(), "otp".into()],
            3,
        );
        assert_eq!(
            t,
            r#"{"v":1,"iss":"https://relay.test","aud":"ws_a","sub":"rp_b","name":"Anna \"A\"","right":"owner","nonce":"n","iat":100,"exp":160,"amr":["pwd","otp"],"gen":3}"#
        );
    }

    #[test]
    fn names_use_only_what_workspaces_accept() {
        assert_eq!(valid_name("  Anna B.  ").unwrap(), "Anna B.");
        assert!(valid_name("anna_b-2@team").is_ok());
        assert!(valid_name(&"a".repeat(40)).is_ok());
        for bad in [
            "",
            "   ",
            &"a".repeat(41),
            "Jürg",
            "Anna<b>",
            "a/b",
            "a\tb",
            "名前",
        ] {
            assert_eq!(
                valid_name(bad).unwrap_err().into_response().status(),
                StatusCode::UNPROCESSABLE_ENTITY,
                "{bad:?}"
            );
        }
    }

    #[test]
    fn recovery_codes_normalise() {
        let codes = new_recovery_codes();
        assert_eq!(codes.len(), 10);
        for c in &codes {
            let n = recovery_norm(c).unwrap();
            assert_eq!(recovery_norm(&c.to_lowercase()), Some(n.clone()));
            assert_eq!(recovery_norm(&n), Some(n));
        }
        assert_eq!(recovery_norm("123456"), None);
    }

    #[test]
    fn dashboard_address_is_an_https_origin() {
        assert_eq!(
            norm_dashboard("https://Work.Example.com/").unwrap(),
            "https://work.example.com"
        );
        assert_eq!(
            norm_dashboard("https://w.example.com:8443").unwrap(),
            "https://w.example.com:8443"
        );
        assert!(norm_dashboard("http://w.example.com").is_err());
        assert!(norm_dashboard("https://w.example.com/x").is_err());
        assert!(norm_dashboard("https://w.example.com/?a").is_err());
        assert!(norm_dashboard("https://u@w.example.com").is_err());
    }

    #[test]
    fn pkce_s256() {
        // RFC 7636 appendix B
        assert!(pkce_ok(
            "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk",
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
        ));
        assert!(!pkce_ok(
            "short",
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
        ));
    }
}
