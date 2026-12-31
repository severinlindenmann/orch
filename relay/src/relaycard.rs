//! Relay keys and the relay card (ORCH-3383, contracts/relay-partners.md sections 2 and 3).
//!
//! Each relay makes one Ed25519 signing key and one X25519 box key, once, and keeps them sealed with the master
//! key in its own database (`relay_keys`). It serves a card signed by the signing key at
//! `GET /.well-known/orch-relay`; partner admins compare the card's code (the msgsig fingerprint of the signing
//! key, 8 groups of 4) by voice. The card is a convenience: trust comes only from that comparison.
//!
//! A relay never makes new keys by itself once it had keys: when the keys are gone (rows missing, or the master key
//! cannot open them), the card is not served and the admin must run `orch-relay admin keys new --confirm-lost`.
use crate::crypto::{self, Key};
use crate::error::*;
use crate::msgsig;
use crate::state::AppState;
use crate::util::*;
use axum::extract::State;
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use curve25519_dalek::montgomery::MontgomeryPoint;
use ed25519_dalek::{Signer, SigningKey};
use rand::RngCore;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use zeroize::Zeroizing;

pub const CARD_PATH: &str = "/.well-known/orch-relay";
/// Purposes of relay statements (msgsig framing, own list so a relay signature can never pass as a workspace's).
pub const PURPOSES: [&str; 8] = [
    "relay-card",
    "relay-hello",
    "relay-accept",
    "relay-call",
    "relay-answer",
    "relay-link",
    "relay-withdraw",
    "relay-state",
];
pub const MAX_CARD_BYTES: usize = 4096;
pub const MAX_NAME_CHARS: usize = 80;
const CARD_FIELDS: [&str; 9] = [
    "v",
    "type",
    "relay_id",
    "name",
    "origin",
    "sign_key",
    "box_key",
    "created_ms",
    "seq",
];

/// `"orch-sig-v1" 0x00 <purpose> 0x00 <signed bytes>`, purposes from `PURPOSES` only.
pub fn signature_input(purpose: &str, signed: &[u8]) -> Vec<u8> {
    assert!(PURPOSES.contains(&purpose), "unknown relay purpose");
    let mut v = Vec::with_capacity(msgsig::SIG_TAG.len() + purpose.len() + 2 + signed.len());
    v.extend_from_slice(msgsig::SIG_TAG);
    v.push(0);
    v.extend_from_slice(purpose.as_bytes());
    v.push(0);
    v.extend_from_slice(signed);
    v
}

/// The box key rule: 32 bytes, high bit clear, u < p, and not a low-order point (a clamped multiplication, which
/// is always by a multiple of 8, gives zero exactly for those), so no shared secret can be forced to zero.
pub fn box_key_ok(k: &[u8]) -> bool {
    let Ok(u) = <[u8; 32]>::try_from(k) else {
        return false;
    };
    if u[31] & 0x80 != 0 {
        return false;
    }
    // u < p = 2^255 - 19, little endian
    let mut p = [0xffu8; 32];
    p[0] = 0xed;
    p[31] = 0x7f;
    let mut lt = false;
    for i in (0..32).rev() {
        if u[i] != p[i] {
            lt = u[i] < p[i];
            break;
        }
    }
    lt && MontgomeryPoint(u).mul_clamped([0x5a; 32]).to_bytes() != [0u8; 32]
}

/// Key id of a box key: 16 hex characters of SHA-256("x25519" + key). An index only.
pub fn box_key_id(public: &[u8; 32]) -> String {
    let mut h = Sha256::new();
    h.update(b"x25519");
    h.update(public);
    hex::encode(&h.finalize()[..8])
}

/// One spelling of an origin: lowercase, no trailing slash or dot, no default port. `None` = not an origin
/// (a path, a query, user info or an IP v6 literal are refused).
pub fn normalize_origin(s: &str) -> Option<String> {
    let s = s.trim().to_ascii_lowercase();
    let s = s.strip_suffix('/').unwrap_or(&s);
    let (scheme, rest) = s.split_once("://")?;
    if !matches!(scheme, "https" | "http") {
        return None;
    }
    let (host, port) = match rest.split_once(':') {
        Some((h, p)) => (h, Some(p)),
        None => (rest, None),
    };
    let host = host.strip_suffix('.').unwrap_or(host);
    // labels of letters, digits and inner dashes; no empty label
    if host.len() > 253
        || !host.split('.').all(|l| {
            !l.is_empty()
                && l.len() <= 63
                && !l.starts_with('-')
                && !l.ends_with('-')
                && l.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-')
        })
    {
        return None;
    }
    let port = match port {
        None => None,
        Some(p) => {
            let n: u16 = p.parse().ok().filter(|n| *n > 0)?;
            if p != n.to_string() {
                return None;
            }
            let default = if scheme == "https" { 443 } else { 80 };
            (n != default).then_some(n)
        }
    };
    Some(match port {
        Some(n) => format!("{scheme}://{host}:{n}"),
        None => format!("{scheme}://{host}"),
    })
}

fn loopback_host(origin: &str) -> bool {
    let rest = origin.split_once("://").map(|x| x.1).unwrap_or("");
    let host = rest.split_once(':').map(|x| x.0).unwrap_or(rest);
    host == "localhost" || host == "127.0.0.1"
}

// ------------------------------------------------------------------ keys in the database

pub struct Keys {
    pub sign: SigningKey,
    pub sign_public: [u8; 32],
    pub box_secret: Zeroizing<[u8; 32]>,
    pub box_public: [u8; 32],
    pub created_ms: i64,
}

/// What the relay's keys are now.
pub enum KeyState {
    Ready(Box<Keys>),
    /// Keys existed once and cannot be loaded (missing rows, or the master key cannot open them).
    Lost,
}

fn meta(c: &Connection, k: &str) -> rusqlite::Result<Option<String>> {
    c.query_row("SELECT v FROM meta WHERE k=?1", [k], |r| r.get(0))
        .optional()
}

/// For what is only shown (never for a decision): a read error shows as nothing.
fn meta_shown(c: &Connection, k: &str) -> Option<String> {
    meta(c, k).ok().flatten()
}

fn set_meta(c: &Connection, k: &str, v: &str) -> rusqlite::Result<()> {
    c.execute(
        "INSERT INTO meta(k,v) VALUES(?1,?2) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
        params![k, v],
    )?;
    Ok(())
}

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS relay_keys(kid TEXT PRIMARY KEY, kind TEXT NOT NULL, public BLOB NOT NULL,
            secret BLOB NOT NULL, created_at INTEGER NOT NULL, state TEXT NOT NULL);",
    )
}

fn aad(kid: &str) -> String {
    format!("relay_keys|{kid}")
}

type Loaded = ([u8; 32], Zeroizing<[u8; 32]>, i64);

/// One current key: `Ok(None)` when it is missing or cannot be opened; a database error is an error.
fn load_kind(c: &Connection, master: &Key, kind: &str) -> rusqlite::Result<Option<Loaded>> {
    let Some((kid, public, secret, at)) = c
        .query_row(
            "SELECT kid, public, secret, created_at FROM relay_keys WHERE kind=?1 AND state='current'",
            [kind],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, Vec<u8>>(1)?,
                    r.get::<_, Vec<u8>>(2)?,
                    r.get::<_, i64>(3)?,
                ))
            },
        )
        .optional()?
    else {
        return Ok(None);
    };
    let Some(plain) = crypto::open(master, &aad(&kid), &secret).map(Zeroizing::new) else {
        return Ok(None);
    };
    let (Ok(public), Ok(secret)) = (
        <[u8; 32]>::try_from(public),
        <[u8; 32]>::try_from(&plain[..]),
    ) else {
        return Ok(None);
    };
    Ok(Some((public, Zeroizing::new(secret), at)))
}

/// The relay's keys: `None` when it never had any (no key row at all and no record of keys), else `Ready` or
/// `Lost`. A database error is an error, never "no keys", so a busy disk can never lead to new keys.
pub fn load(c: &Connection, master: &Key) -> rusqlite::Result<Option<KeyState>> {
    let rows: i64 = c.query_row("SELECT COUNT(*) FROM relay_keys", [], |r| r.get(0))?;
    let made = rows > 0 || meta(c, "relay_keys_made")?.is_some();
    let sign = load_kind(c, master, "sign")?;
    let bx = load_kind(c, master, "box")?;
    Ok(match (sign, bx) {
        (Some((sp, ss, at)), Some((bp, bs, _))) => {
            let sk = SigningKey::from_bytes(&ss);
            if sk.verifying_key().to_bytes() != sp
                || MontgomeryPoint::mul_base_clamped(*bs).to_bytes() != bp
            {
                Some(KeyState::Lost)
            } else {
                Some(KeyState::Ready(Box::new(Keys {
                    sign: sk,
                    sign_public: sp,
                    box_secret: bs,
                    box_public: bp,
                    created_ms: at,
                })))
            }
        }
        _ if made => Some(KeyState::Lost),
        _ => None,
    })
}

fn make_keys(c: &Connection, master: &Key) -> rusqlite::Result<()> {
    let ms = now_ms();
    let mut seed = Zeroizing::new([0u8; 32]);
    loop {
        rand::rngs::OsRng.fill_bytes(&mut *seed);
        let sk = SigningKey::from_bytes(&seed);
        if msgsig::registration_key_ok(sk.verifying_key().as_bytes()) {
            break;
        }
    }
    let sign_public = SigningKey::from_bytes(&seed).verifying_key().to_bytes();
    let mut box_secret = Zeroizing::new([0u8; 32]);
    rand::rngs::OsRng.fill_bytes(&mut *box_secret);
    let box_public = MontgomeryPoint::mul_base_clamped(*box_secret).to_bytes();
    let skid = msgsig::key_id(&sign_public);
    let bkid = box_key_id(&box_public);
    c.execute(
        "UPDATE relay_keys SET state='retired' WHERE state='current'",
        [],
    )?;
    for (kid, kind, public, secret) in [
        (&skid, "sign", sign_public, &seed),
        (&bkid, "box", box_public, &box_secret),
    ] {
        c.execute(
            "INSERT INTO relay_keys(kid, kind, public, secret, created_at, state) VALUES(?1,?2,?3,?4,?5,'current')",
            params![kid, kind, public.to_vec(), crypto::seal(master, &aad(kid), &secret[..]), ms],
        )?;
    }
    set_meta(c, "relay_keys_made", "1")?;
    Ok(())
}

fn now_ms() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis() as i64)
        .unwrap_or(0)
}

/// At start: make the keys and the relay id once (one transaction); never again after that. Also moves the card
/// `seq` on when the relay's name or public address changed since the last card.
pub fn ensure(c: &mut Connection, master: &Key, origin: &str) -> rusqlite::Result<()> {
    let tx = c.transaction()?;
    init(&tx)?;
    tx.execute(
        "INSERT INTO meta(k,v) VALUES('relay_id',?1) ON CONFLICT(k) DO NOTHING",
        [rand_id("rl_", 10)],
    )?;
    if load(&tx, master)?.is_none() {
        make_keys(&tx, master)?;
    }
    bump_seq_if_changed(&tx, origin)?;
    tx.commit()
}

fn bump_seq_if_changed(c: &Connection, origin: &str) -> rusqlite::Result<()> {
    let origin = normalize_origin(origin).unwrap_or_else(|| origin.to_string());
    let name = relay_name(c, &origin);
    let now = format!("{origin}\n{name}");
    if meta(c, "card_for")?.as_deref() != Some(now.as_str()) {
        let seq = meta(c, "card_seq")?
            .and_then(|s| s.parse::<i64>().ok())
            .unwrap_or(0);
        set_meta(c, "card_seq", &(seq + 1).to_string())?;
        set_meta(c, "card_for", &now)?;
    }
    Ok(())
}

/// After `keys new --confirm-lost`: new keys (the old rows retired), the same relay id, the next card `seq`.
pub fn new_after_loss(c: &mut Connection, master: &Key) -> Result<(), ApiError> {
    let tx = c.transaction()?;
    init(&tx)?;
    if let Some(KeyState::Ready(_)) = load(&tx, master)? {
        return Err(conflict(
            "This relay's keys are fine. New keys are only for keys that are lost.",
        ));
    }
    make_keys(&tx, master)?;
    let seq = meta(&tx, "card_seq")?
        .and_then(|s| s.parse::<i64>().ok())
        .unwrap_or(0);
    set_meta(&tx, "card_seq", &(seq + 1).to_string())?;
    tx.commit()?;
    Ok(())
}

/// The relay's name on its card: the admin's name for it, else the host of its public address (at most
/// `MAX_NAME_CHARS`).
pub fn relay_name(c: &Connection, origin: &str) -> String {
    meta_shown(c, "relay_name")
        .filter(|n| name_ok(n))
        .unwrap_or_else(|| {
            let host = origin.split_once("://").map(|x| x.1).unwrap_or(origin);
            host.chars().take(MAX_NAME_CHARS).collect()
        })
}

/// May this be a relay's name on its card (contract relay-partners.md 3).
fn name_ok(n: &str) -> bool {
    n.trim() == n && !n.is_empty() && n.chars().count() <= MAX_NAME_CHARS && plain_name(n)
}

/// The admin's name for this relay (#6101), or None for the host of its address again. The card's `seq` moves on
/// when the name changed, in the same transaction.
pub fn set_name(c: &mut Connection, origin: &str, name: Option<&str>) -> Result<(), ApiError> {
    if name.is_some_and(|n| !name_ok(n)) {
        return Err(invalid(format!(
            "A relay's name is 1 to {MAX_NAME_CHARS} plain characters, with no hidden ones."
        )));
    }
    let tx = c.transaction()?;
    match name {
        Some(n) => set_meta(&tx, "relay_name", n)?,
        None => {
            tx.execute("DELETE FROM meta WHERE k='relay_name'", [])?;
        }
    }
    bump_seq_if_changed(&tx, origin)?;
    tx.commit()?;
    Ok(())
}

/// A relay's name shows as what it is (contract relay-partners.md 3, ORCH-3668): written in NFC, no control, format
/// (bidi, zero-width), private-use, line or paragraph separator characters, no space but U+0020, and none of the
/// other invisible code points listed in the contract. So no name hides characters or shows reversed; letters that
/// only look alike are not covered (the admins compare the code for that).
pub fn plain_name(s: &str) -> bool {
    use unicode_general_category::GeneralCategory as G;
    unicode_normalization::is_nfc(s)
        && s.chars().all(|c| {
            !(c != ' ' && unicode_general_category::get_general_category(c) == G::SpaceSeparator)
                && !unseen(c)
        })
}

/// A character that shows nothing, or nothing anybody could know.
pub(crate) fn unseen(c: char) -> bool {
    use unicode_general_category::GeneralCategory as G;
    matches!(
        unicode_general_category::get_general_category(c),
        G::Control
            | G::Format
            | G::PrivateUse
            | G::Surrogate
            | G::LineSeparator
            | G::ParagraphSeparator
    ) || invisible(c)
}

/// Code points that show nothing although their category is a letter, mark or symbol (fillers, variation
/// selectors, the combining grapheme joiner, the braille blank) or are not given out yet but are kept invisible
/// (U+2065, U+FFF0-FFF8, the rest of U+E0000-E0FFF): fixed numbers, so readers on other Unicode versions agree.
fn invisible(c: char) -> bool {
    matches!(c as u32,
        0x034F | 0x115F..=0x1160 | 0x17B4..=0x17B5 | 0x180B..=0x180F | 0x2800 | 0x3164
        | 0x2065 | 0xFE00..=0xFE0F | 0xFFA0 | 0xFFF0..=0xFFF8 | 0x1D173..=0x1D17A | 0xE0000..=0xE0FFF)
}

// ------------------------------------------------------------------ the card

/// The signed card body `{"card", "sig"}` (base64url, no padding), built once at start and after new keys and
/// kept in memory (`App::relay_card`): the public route never touches the database or a private key. The card
/// bytes are fixed for the same keys, name, address and `seq` (Ed25519 signatures are deterministic), so partners
/// can pin them. A card this relay's own reader would refuse (an `http` address, a bad name) is never served.
pub fn build_card(c: &Connection, master: &Key, origin: &str) -> Option<String> {
    let body = card_body(c, master, origin)?.to_string();
    let check = Expect {
        origin: Some(origin),
        allow_loopback_http: crate::partners::test_loopback(),
        ..Default::default()
    };
    match verify_card(body.as_bytes(), &check) {
        Ok(_) => Some(body),
        Err(e) => {
            tracing::warn!(
                "the relay card is not served: it fails its own check ({}); is ORCH_RELAY_PUBLIC_ORIGIN an https address?",
                e.code()
            );
            None
        }
    }
}

fn card_body(c: &Connection, master: &Key, origin: &str) -> Option<Value> {
    let Ok(Some(KeyState::Ready(k))) = load(c, master) else {
        return None;
    };
    let origin = normalize_origin(origin)?;
    let card = json!({
        "v": 1,
        "type": "relay-card",
        "relay_id": meta_shown(c, "relay_id")?,
        "name": relay_name(c, &origin),
        "origin": origin,
        "sign_key": URL_SAFE_NO_PAD.encode(k.sign_public),
        "box_key": URL_SAFE_NO_PAD.encode(k.box_public),
        "created_ms": k.created_ms,
        "seq": meta_shown(c, "card_seq").and_then(|s| s.parse::<i64>().ok()).unwrap_or(1),
    });
    // fixed field order, compact
    let mut bytes = b"{".to_vec();
    for (i, f) in CARD_FIELDS.iter().enumerate() {
        if i > 0 {
            bytes.push(b',');
        }
        bytes.extend(serde_json::to_vec(f).ok()?);
        bytes.push(b':');
        bytes.extend(serde_json::to_vec(&card[*f]).ok()?);
    }
    bytes.push(b'}');
    let sig = k.sign.sign(&signature_input("relay-card", &bytes));
    Some(
        json!({"card": URL_SAFE_NO_PAD.encode(&bytes), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())}),
    )
}

/// A checked card.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Card {
    pub relay_id: String,
    pub name: String,
    pub origin: String,
    pub sign_key: [u8; 32],
    pub box_key: [u8; 32],
    pub created_ms: i64,
    pub seq: i64,
    /// The exact signed bytes (what a partner pins).
    pub bytes: Vec<u8>,
}

impl Card {
    pub fn fingerprint(&self) -> String {
        msgsig::fingerprint(&self.sign_key)
    }
}

/// What the reader expects of a card; `None` = not checked.
#[derive(Default)]
pub struct Expect<'a> {
    /// The address the card was fetched from.
    pub origin: Option<&'a str>,
    /// The code the other admin gave (8 groups of 4, spaces and case ignored).
    pub fingerprint: Option<&'a str>,
    pub relay_id: Option<&'a str>,
    /// Tests only: an `http://` loopback origin passes.
    pub allow_loopback_http: bool,
}

/// Why a card is refused; `code()` is the contract's code.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CardError {
    TooBig,
    BadJson(&'static str),
    BadField(&'static str),
    BadKey,
    BadBoxKey,
    BadSignature,
    WrongOrigin,
    WrongFingerprint,
    WrongRelay,
}

impl CardError {
    pub fn code(&self) -> &'static str {
        match self {
            CardError::TooBig => "too_big",
            CardError::BadJson(_) => "bad_json",
            CardError::BadField(_) => "bad_field",
            CardError::BadKey => "bad_key",
            CardError::BadBoxKey => "bad_box_key",
            CardError::BadSignature => "bad_signature",
            CardError::WrongOrigin => "wrong_origin",
            CardError::WrongFingerprint => "wrong_fingerprint",
            CardError::WrongRelay => "wrong_relay",
        }
    }
}

fn fp_norm(s: &str) -> String {
    s.chars()
        .filter(|c| !c.is_whitespace() && *c != '-')
        .map(|c| c.to_ascii_uppercase())
        .collect()
}

fn key32(m: &Map<String, Value>, k: &'static str) -> Result<[u8; 32], CardError> {
    let s = m
        .get(k)
        .and_then(Value::as_str)
        .ok_or(CardError::BadField(k))?;
    msgsig::b64url_decode_strict(s)
        .and_then(|b| <[u8; 32]>::try_from(b).ok())
        .ok_or(CardError::BadField(k))
}

/// Read and check a served card body `{"card", "sig"}`: size, strict JSON, every field, both keys, the signature
/// (strict, by the card's own signing key) and what the reader expects. Nothing is trusted before the signature.
pub fn verify_card(body: &[u8], expect: &Expect) -> Result<Card, CardError> {
    if body.len() > 2 * MAX_CARD_BYTES {
        return Err(CardError::TooBig);
    }
    let outer = msgsig::read_strict_json(body).map_err(CardError::BadJson)?;
    if outer.len() != 2 {
        return Err(CardError::BadField("body"));
    }
    let get = |k: &'static str| {
        outer
            .get(k)
            .and_then(Value::as_str)
            .and_then(msgsig::b64url_decode_strict)
            .ok_or(CardError::BadField(k))
    };
    let (bytes, sig) = (get("card")?, get("sig")?);
    if bytes.len() > MAX_CARD_BYTES {
        return Err(CardError::TooBig);
    }
    if sig.len() != 64 {
        return Err(CardError::BadField("sig"));
    }
    let m = msgsig::read_strict_json(&bytes).map_err(CardError::BadJson)?;
    if m.len() != CARD_FIELDS.len() || CARD_FIELDS.iter().any(|f| !m.contains_key(*f)) {
        return Err(CardError::BadField("fields"));
    }
    if !(m["v"].is_i64() && m["v"].as_i64() == Some(1)) {
        return Err(CardError::BadField("v"));
    }
    if m["type"].as_str() != Some("relay-card") {
        return Err(CardError::BadField("type"));
    }
    let relay_id = m["relay_id"].as_str().unwrap_or("");
    if !valid_id(relay_id, "rl_", 10) {
        return Err(CardError::BadField("relay_id"));
    }
    let name = m["name"].as_str().ok_or(CardError::BadField("name"))?;
    if name.trim() != name
        || name.is_empty()
        || name.chars().count() > MAX_NAME_CHARS
        || !plain_name(name)
    {
        return Err(CardError::BadField("name"));
    }
    let origin = m["origin"].as_str().ok_or(CardError::BadField("origin"))?;
    let https = origin.starts_with("https://")
        || (expect.allow_loopback_http && origin.starts_with("http://") && loopback_host(origin));
    if !https || normalize_origin(origin).as_deref() != Some(origin) {
        return Err(CardError::BadField("origin"));
    }
    let int = |k: &'static str, min: i64| {
        m[k].as_i64()
            .filter(|n| *n >= min && *n <= msgsig::MAX_SAFE_INT && m[k].is_i64())
            .ok_or(CardError::BadField(k))
    };
    let (created_ms, seq) = (int("created_ms", 0)?, int("seq", 1)?);
    let sign_key = key32(&m, "sign_key")?;
    if !msgsig::registration_key_ok(&sign_key) {
        return Err(CardError::BadKey);
    }
    let box_key = key32(&m, "box_key")?;
    if !box_key_ok(&box_key) {
        return Err(CardError::BadBoxKey);
    }
    if !msgsig::verify_raw(&sign_key, &signature_input("relay-card", &bytes), &sig) {
        return Err(CardError::BadSignature);
    }
    if let Some(o) = expect.origin {
        if normalize_origin(o).as_deref() != Some(origin) {
            return Err(CardError::WrongOrigin);
        }
    }
    let card = Card {
        relay_id: relay_id.to_string(),
        name: name.to_string(),
        origin: origin.to_string(),
        sign_key,
        box_key,
        created_ms,
        seq,
        bytes,
    };
    if let Some(f) = expect.fingerprint {
        if !ct_eq(&fp_norm(f), &fp_norm(&card.fingerprint())) {
            return Err(CardError::WrongFingerprint);
        }
    }
    if let Some(r) = expect.relay_id {
        if r != card.relay_id {
            return Err(CardError::WrongRelay);
        }
    }
    Ok(card)
}

// ------------------------------------------------------------------ routes

/// `GET /.well-known/orch-relay` (public, no sign-in).
pub async fn serve(State(app): State<AppState>) -> Response {
    let body = app.relay_card.lock().unwrap().clone();
    match body {
        Some(b) => (
            StatusCode::OK,
            [
                (header::CACHE_CONTROL, "public, max-age=300"),
                (header::CONTENT_TYPE, "application/json"),
            ],
            b,
        )
            .into_response(),
        None => ApiError {
            status: StatusCode::SERVICE_UNAVAILABLE,
            code: "no_card",
            message: "This relay has no card right now.".into(),
        }
        .into_response(),
    }
}

/// What the admin page and `orch-relay admin keys show` show.
pub fn info(c: &Connection, master: &Key, origin: &str) -> Value {
    let origin = normalize_origin(origin).unwrap_or_else(|| origin.to_string());
    let relay_id = meta_shown(c, "relay_id");
    match load(c, master).ok().flatten() {
        Some(KeyState::Ready(k)) => json!({
            "state": "ready",
            "relay_id": relay_id,
            "name": relay_name(c, &origin),
            "origin": origin,
            "fingerprint": msgsig::fingerprint(&k.sign_public),
            "key_id": msgsig::key_id(&k.sign_public),
            "box_key_id": box_key_id(&k.box_public),
            "created_at": fmt_time(k.created_ms / 1000),
            "card_path": CARD_PATH,
            "card_https": origin.starts_with("https://"),
        }),
        Some(KeyState::Lost) => json!({
            "state": "lost",
            "relay_id": relay_id,
            "name": relay_name(c, &origin),
            "origin": origin,
        }),
        None => json!({"state": "none", "relay_id": relay_id, "origin": origin}),
    }
}

/// `GET /admin/api/relay-card`
pub async fn admin_show(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    crate::auth::admin(&app, &h)?;
    let served = app.relay_card.lock().unwrap().is_some();
    let c = app.db.lock().unwrap();
    let mut v = info(&c, &app.key, &app.cfg.public_url);
    v["card_served"] = served.into();
    Ok(Json(v))
}

/// `PUT /admin/api/relay-card` `{"name": "Acme AG"}`, or `{"name": null}` for the host of the address: the name
/// partners see. The new card is served at once.
pub async fn admin_set_name(
    State(app): State<AppState>,
    h: HeaderMap,
    body: axum::body::Bytes,
) -> Res<Json<Value>> {
    crate::auth::admin(&app, &h)?;
    let v = crate::api::parse_body(&body)?;
    let name = match v.get("name") {
        Some(Value::Null) => None,
        Some(Value::String(s)) => Some(s.trim()),
        _ => {
            return Err(invalid(
                "Send {\"name\": \"<the relay's name>\"}, or null for its address.",
            ))
        }
    };
    let mut c = app.db.lock().unwrap();
    set_name(&mut c, &app.cfg.public_url, name)?;
    let card = build_card(&c, &app.key, &app.cfg.public_url);
    let served = card.is_some();
    *app.relay_card.lock().unwrap() = card;
    let mut v = info(&c, &app.key, &app.cfg.public_url);
    v["card_served"] = served.into();
    Ok(Json(v))
}

/// `POST /admin/api/relay-keys/new` `{"confirm": "lost"}`: only when the keys are lost.
pub async fn admin_new(
    State(app): State<AppState>,
    h: HeaderMap,
    body: axum::body::Bytes,
) -> Res<Json<Value>> {
    crate::auth::admin(&app, &h)?;
    let v = crate::api::parse_body(&body)?;
    if v.get("confirm").and_then(Value::as_str) != Some("lost") {
        return Err(invalid(
            "Send {\"confirm\": \"lost\"}: new keys are only for keys that are lost.",
        ));
    }
    let mut c = app.db.lock().unwrap();
    new_after_loss(&mut c, &app.key)?;
    let card = build_card(&c, &app.key, &app.cfg.public_url);
    let served = card.is_some();
    *app.relay_card.lock().unwrap() = card;
    let mut v = info(&c, &app.key, &app.cfg.public_url);
    v["card_served"] = served.into();
    Ok(Json(v))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_stored_name_with_hidden_characters_falls_back_to_the_host() {
        let c = Connection::open_in_memory().unwrap();
        c.execute_batch("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);")
            .unwrap();
        let origin = "https://relay.acme.example";
        assert_eq!(relay_name(&c, origin), "relay.acme.example");
        set_meta(&c, "relay_name", "Acme AG").unwrap();
        assert_eq!(relay_name(&c, origin), "Acme AG");
        for bad in [
            "Acme\u{200b} AG",
            "Acme \u{202e}GA",
            "Zu\u{308}rich",
            "Acme\u{a0}AG",
        ] {
            set_meta(&c, "relay_name", bad).unwrap();
            assert_eq!(relay_name(&c, origin), "relay.acme.example", "{bad:?}");
        }
    }

    #[test]
    fn plain_names_in_any_script_pass() {
        for ok in [
            "Acme AG",
            "Acme Z\u{fc}rich",
            "\u{682a}\u{5f0f}\u{4f1a}\u{793e}",
            "\u{645}\u{62b}\u{627}\u{644}",
        ] {
            assert!(plain_name(ok), "{ok:?}");
        }
    }
}
