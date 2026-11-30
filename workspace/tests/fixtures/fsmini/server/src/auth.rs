//! Sign-in by e-mail (plan section "Sign-in by e-mail").
//! A reader sends first name + e-mail; the server mails a 6-digit code and a link (both one use, 15 minutes).
//! Either one gives a signed session (default 365 days, config guest.sessionDays) kept in SQLite, so removing
//! a reader or signing out ends it. Limits: 5 codes per address per hour, 5 wrong tries per code, a global cap
//! of mails per hour, and the same answer for known and unknown addresses.
//! Who may sign in: config.json guest.allow = "invited" (default: guests.json or approved readers) | "anyone".
use crate::api::{json, need};
use crate::mail::{signin_text, Mail};
use crate::util::{ct_eq, now_secs, random_bytes, sha_hex};
use crate::{err, App, Res, Q, S};
use axum::extract::{Path, Query, State};
use axum::http::{header, Extensions, HeaderMap};
use axum::response::Response;
use axum::Json;
use hmac::{Hmac, Mac};
use serde_json::{json, Value};
use sha2::Sha256;

pub const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS readers(id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL, status TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL, last_seen INTEGER, invited_by TEXT NOT NULL DEFAULT 'self', first_signin INTEGER, last_signin INTEGER, updated INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS signin_codes(id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT NOT NULL, code_hash TEXT NOT NULL, link_hash TEXT NOT NULL UNIQUE, created INTEGER NOT NULL, expires INTEGER NOT NULL, tries INTEGER NOT NULL DEFAULT 0, used INTEGER NOT NULL DEFAULT 0, mailed INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS signin_codes_email ON signin_codes(email, created);
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, reader_id INTEGER NOT NULL REFERENCES readers(id) ON DELETE CASCADE, created INTEGER NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS comments(id INTEGER PRIMARY KEY, trip TEXT NOT NULL, day TEXT NOT NULL, reader_id INTEGER NOT NULL, name TEXT NOT NULL, text TEXT NOT NULL, ts INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS comments_td ON comments(trip, day);
CREATE TABLE IF NOT EXISTS reactions(trip TEXT NOT NULL, day TEXT NOT NULL, reader_id INTEGER NOT NULL, kind TEXT NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY(trip, day, reader_id, kind));
";

/// Client address for the per-IP limit. X-Forwarded-For is read only when the TCP peer is a trusted proxy
/// (loopback or MINI_TRUSTED_PROXIES); then the right-most entry that is not a trusted proxy counts.
/// IPv6 addresses count per /64, so one host cannot rotate through its own range.
fn client_ip(app: &App, h: &HeaderMap, ext: &Extensions) -> String {
    use std::net::IpAddr;
    let trusted = |ip: &IpAddr| ip.is_loopback() || app.trusted_proxies.contains(ip);
    // no peer address only happens in-process (tests); treat like a local proxy
    let peer: Option<IpAddr> = ext.get::<axum::extract::ConnectInfo<std::net::SocketAddr>>().map(|c| c.0.ip());
    let mut ip = peer;
    if peer.as_ref().map(trusted).unwrap_or(true) {
        if let Some(x) = h.get("x-forwarded-for").and_then(|v| v.to_str().ok()) {
            if let Some(c) = x.rsplit(',').filter_map(|p| p.trim().parse::<IpAddr>().ok()).find(|p| !trusted(p)) {
                ip = Some(c);
            }
        }
    }
    match ip {
        Some(IpAddr::V6(v6)) if v6.to_ipv4_mapped().is_none() => {
            let s = v6.segments();
            format!("{:x}:{:x}:{:x}:{:x}::/64", s[0], s[1], s[2], s[3])
        }
        Some(IpAddr::V6(v6)) => v6.to_ipv4_mapped().unwrap().to_string(),
        Some(v4) => v4.to_string(),
        None => "local".into(),
    }
}

/// 429 when this IP made MINI_IP_PER_HOUR sign-in attempts (starts plus failed verifies/links) in the last hour.
fn ip_check(app: &App, ip: &str) -> Result<(), crate::E> {
    let now = now_secs();
    let m = app.ip_hits.lock().unwrap();
    let n = m.get(ip).map(|v| v.iter().filter(|t| **t > now - 3600).count()).unwrap_or(0);
    if n as i64 >= app.ip_per_hour {
        return Err(err(429, "too many sign-in attempts from this network; try again later"));
    }
    Ok(())
}

const MAX_IPS: usize = 20_000;

fn ip_hit(app: &App, ip: &str) {
    let now = now_secs();
    let mut m = app.ip_hits.lock().unwrap();
    if !m.contains_key(ip) && m.len() >= MAX_IPS {
        m.retain(|_, v| v.iter().any(|t| *t > now - 3600));
        if m.len() >= MAX_IPS {
            // still full: forget the address that was quiet the longest
            if let Some(k) = m.iter().min_by_key(|(_, v)| v.last().copied().unwrap_or(0)).map(|(k, _)| k.clone()) {
                m.remove(&k);
            }
        }
    }
    let v = m.entry(ip.to_string()).or_default();
    v.retain(|t| *t > now - 3600);
    v.push(now);
}

/// Brings an older database up to SCHEMA (columns added after the first release of a table).
pub fn migrate(db: &rusqlite::Connection) -> Result<(), String> {
    let cols: Vec<String> = db.prepare("PRAGMA table_info(readers)").and_then(|mut st| st.query_map([], |r| r.get::<_, String>(1)).map(|it| it.flatten().collect())).map_err(|e| e.to_string())?;
    if !cols.iter().any(|c| c == "approved") {
        db.execute_batch("ALTER TABLE readers ADD COLUMN approved INTEGER NOT NULL DEFAULT 0;").map_err(|e| e.to_string())?;
    }
    // contacts (docs/api.md "Contacts"): who invited them, first and last sign-in, time of the last change
    if !cols.iter().any(|c| c == "updated") {
        // one transaction: a start cut off half-way must not leave some of the columns behind
        db.execute_batch(
            "BEGIN;
             ALTER TABLE readers ADD COLUMN invited_by TEXT NOT NULL DEFAULT 'self';
             ALTER TABLE readers ADD COLUMN first_signin INTEGER;
             ALTER TABLE readers ADD COLUMN last_signin INTEGER;
             ALTER TABLE readers ADD COLUMN updated INTEGER NOT NULL DEFAULT 0;
             UPDATE readers SET invited_by = 'owner' WHERE approved = 1;
             UPDATE readers SET first_signin = created, last_signin = last_seen WHERE last_seen IS NOT NULL;
             UPDATE readers SET updated = created;
             COMMIT;",
        ).map_err(|e| {
            let _ = db.execute_batch("ROLLBACK;");
            e.to_string()
        })?;
    }
    // the weekly teaser: language, on/off, send log
    crate::teaser::migrate(db)
}

pub const CODE_SECS: i64 = 15 * 60;
const MAX_PENDING: i64 = 1000;
pub const CODES_PER_HOUR: i64 = 5;
pub const TRIES_PER_CODE: i64 = 5;
const COOKIE: &str = "mini_session";

#[derive(Clone, Debug)]
pub struct Reader {
    pub id: i64,
    pub name: String,
    pub email: String,
}

type HmacSha = Hmac<Sha256>;

fn mac_hex(secret: &[u8], s: &str) -> String {
    let mut m = HmacSha::new_from_slice(secret).unwrap();
    m.update(s.as_bytes());
    hex::encode(m.finalize().into_bytes())
}

pub fn sign_session(secret: &[u8], sid: &str, exp: i64) -> String {
    let body = format!("s1.{sid}.{exp}");
    let sig = mac_hex(secret, &body);
    format!("{body}.{sig}")
}

/// (session id, expiry) when the signature is right; expiry is NOT checked here.
pub fn verify_session(secret: &[u8], tok: &str) -> Option<(String, i64)> {
    let (body, sig) = tok.rsplit_once('.')?;
    let mut m = HmacSha::new_from_slice(secret).ok()?;
    m.update(body.as_bytes());
    m.verify_slice(&hex::decode(sig).ok()?).ok()?; // constant time
    let mut p = body.split('.');
    (p.next()? == "s1").then_some(())?;
    let sid = p.next()?.to_string();
    let exp: i64 = p.next()?.parse().ok()?;
    p.next().is_none().then_some((sid, exp))
}

fn code_hash(secret: &[u8], email: &str, code: &str) -> String {
    mac_hex(secret, &format!("code|{email}|{code}"))
}

/// Session token from cookie `mini_session`, `Authorization: Reader|Bearer <token>`, or `?g=` (no-cookie fallback).
fn token_from(h: &HeaderMap, q: &std::collections::HashMap<String, String>) -> Option<String> {
    if let Some(g) = q.get("g") {
        return Some(g.clone());
    }
    if let Some((_, t)) = h.get(header::AUTHORIZATION).and_then(|v| v.to_str().ok()).and_then(|v| v.split_once(' ')) {
        if t.trim().starts_with("s1.") {
            return Some(t.trim().to_string());
        }
    }
    let c = h.get(header::COOKIE)?.to_str().ok()?;
    c.split(';').filter_map(|p| p.trim().strip_prefix("mini_session=")).next().map(String::from)
}

/// The signed-in reader, or None (bad token, expired, signed out, removed).
pub fn reader(app: &App, h: &HeaderMap, q: &std::collections::HashMap<String, String>) -> Option<Reader> {
    let (sid, exp) = verify_session(&app.secret, &token_from(h, q)?)?;
    let now = now_secs();
    if exp <= now {
        return None;
    }
    let db = app.db.lock().unwrap();
    let r = db
        .query_row(
            "SELECT r.id, r.name, r.email FROM sessions s JOIN readers r ON r.id = s.reader_id WHERE s.id = ?1 AND s.expires > ?2 AND r.status = 'active'",
            rusqlite::params![sid, now],
            |r| Ok(Reader { id: r.get(0)?, name: r.get(1)?, email: r.get(2)? }),
        )
        .ok()?;
    let _ = db.execute("UPDATE readers SET last_seen = ?1 WHERE id = ?2 AND (last_seen IS NULL OR last_seen < ?1 - 3600)", rusqlite::params![now, r.id]);
    Some(r)
}

pub fn need_reader(app: &App, h: &HeaderMap, q: &std::collections::HashMap<String, String>) -> Result<Reader, crate::E> {
    reader(app, h, q).ok_or_else(|| err(401, "sign-in required"))
}

pub fn clean_name(v: &Value) -> String {
    v.as_str().unwrap_or("").chars().filter(|c| !c.is_control()).collect::<String>().trim().chars().take(40).collect::<String>().trim().to_string()
}

pub fn norm_email(v: &Value) -> Option<String> {
    let e = v.as_str()?.trim().to_lowercase();
    if e.len() < 3 || e.len() > 254 || e.chars().any(|c| c.is_whitespace() || c.is_control() || "<>,;\"'()[]\\".contains(c)) {
        return None;
    }
    let (local, domain) = e.split_once('@')?;
    if local.is_empty() || domain.contains('@') || !domain.contains('.') || domain.starts_with('.') || domain.ends_with('.') {
        return None;
    }
    Some(e)
}

#[derive(PartialEq, Debug)]
pub(crate) enum Allow {
    Yes,
    No,
    Removed,
}

/// Addresses in content/guests.json: ["a@x.ch", {"email": "b@y.ch", "name": "B"}] or {"guests": [...]}.
fn invited(app: &App, email: &str) -> bool {
    guests(app).iter().any(|(e, _)| e == email)
}

/// (normalized e-mail, name) of every address in guests.json.
pub fn guests(app: &App) -> Vec<(String, String)> {
    let Some(v) = std::fs::read(app.content.join("guests.json")).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()) else { return vec![] };
    let list = v.as_array().cloned().or_else(|| v["guests"].as_array().cloned()).unwrap_or_default();
    list.iter()
        .filter_map(|g| {
            let e = norm_email(&json!(g.as_str().or_else(|| g["email"].as_str())?))?;
            Some((e, clean_name(&g["name"])))
        })
        .collect()
}

pub fn allow_mode(app: &App) -> String {
    app.config()["guest"]["allow"].as_str().filter(|m| *m == "anyone").unwrap_or("invited").to_string()
}

/// removed: never. anyone: yes. invited: in guests.json now, or approved by the owner (having signed in
/// before is not enough, so dropping an address from guests.json stops new sign-ins).
pub(crate) fn allowed(app: &App, db: &rusqlite::Connection, email: &str) -> Allow {
    let row: Option<(String, i64)> = match db.query_row("SELECT status, approved FROM readers WHERE email = ?1", [email], |r| Ok((r.get(0)?, r.get(1)?))) {
        Ok(r) => Some(r),
        Err(rusqlite::Error::QueryReturnedNoRows) => None,
        Err(e) => {
            // fail closed: a database problem never lets anyone in
            eprintln!("readers lookup failed: {e}");
            return Allow::No;
        }
    };
    match row {
        Some((s, _)) if s == "removed" => Allow::Removed,
        _ if allow_mode(app) == "anyone" => Allow::Yes,
        Some((_, 1)) => Allow::Yes,
        _ if invited(app, email) => Allow::Yes,
        _ => Allow::No,
    }
}

fn session_days(app: &App) -> i64 {
    app.config()["guest"]["sessionDays"].as_i64().unwrap_or(365).clamp(1, 3650)
}

fn six_digits() -> String {
    let b = random_bytes(8);
    let n = u64::from_le_bytes(b.try_into().unwrap());
    format!("{:06}", n % 1_000_000)
}

/// MINI_PUBLIC_URL; the Host header only in log mode (no mail leaves the server; startup refuses SMTP without it).
pub(crate) fn link_base(app: &App, h: &HeaderMap) -> String {
    let base = app.public_url.clone().unwrap_or_else(|| format!("http://{}/", h.get(header::HOST).and_then(|v| v.to_str().ok()).unwrap_or("localhost")));
    if base.ends_with('/') { base } else { format!("{base}/") }
}

/// The path part of MINI_PUBLIC_URL ("/a/travel/"), so other apps on the same host never receive the cookie.
fn cookie_path(app: &App) -> String {
    let p = app.public_url.as_deref().and_then(|u| u.split_once("://")).and_then(|(_, rest)| rest.find('/').map(|i| rest[i..].to_string())).unwrap_or_else(|| "/".into());
    let p = p.split(['?', '#']).next().unwrap_or("/").to_string();
    if p.chars().all(|c| c.is_ascii_alphanumeric() || "/-_.~".contains(c)) { p } else { "/".into() }
}

fn cookie(app: &App, tok: &str, max_age: i64) -> String {
    let secure = if app.public_url.as_deref().map(|u| u.starts_with("https:")).unwrap_or(false) { "; Secure" } else { "" };
    format!("{COOKIE}={tok}; Path={}; Max-Age={max_age}; SameSite=Lax; HttpOnly{secure}", cookie_path(app))
}

/// POST api/auth/start {name, email, lang?} -> always {"sent":true} for a valid request (also for addresses that may not sign in).
pub async fn start(State(app): S, headers: HeaderMap, ext: Extensions, Json(b): Json<Value>) -> Res {
    let ip = client_ip(&app, &headers, &ext);
    ip_check(&app, &ip)?;
    ip_hit(&app, &ip);
    let name = clean_name(&b["name"]);
    let email = norm_email(&b["email"]).ok_or_else(|| err(400, "a valid e-mail address is required"))?;
    if name.is_empty() {
        return Err(err(400, "first name required"));
    }
    let lang = b["lang"].as_str().filter(|l| ["de", "en", "hu"].contains(l)).unwrap_or("de").to_string();
    // the language the reader uses on the site (any two-letter code), kept for the weekly teaser
    let site_lang = crate::teaser::clean_lang(&b["lang"]);
    let now = now_secs();
    let code = six_digits();
    let link_tok = hex::encode(random_bytes(24));
    let ok = {
        let db = app.db.lock().unwrap();
        let _ = db.execute("DELETE FROM signin_codes WHERE created < ?1", [now - 86400]);
        let n: i64 = db.query_row("SELECT COUNT(*) FROM signin_codes WHERE email = ?1 AND created > ?2", rusqlite::params![email, now - 3600], |r| r.get(0)).map_err(|e| err(500, &e.to_string()))?;
        if n >= CODES_PER_HOUR {
            return Err(err(429, "too many codes for this address; try again in an hour"));
        }
        let sent: i64 = db.query_row("SELECT COUNT(*) FROM signin_codes WHERE mailed = 1 AND created > ?1", [now - 3600], |r| r.get(0)).map_err(|e| err(500, &e.to_string()))?;
        if sent >= app.mail_per_hour {
            return Err(err(429, "too many sign-in mails right now; try again later"));
        }
        let allow = allowed(&app, &db, &email);
        db.execute(
            "INSERT INTO signin_codes(email, name, code_hash, link_hash, created, expires, mailed, lang) VALUES (?1,?2,?3,?4,?5,?6,?7,?8)",
            rusqlite::params![email, name, code_hash(&app.secret, &email, &code), sha_hex(link_tok.as_bytes()), now, now + CODE_SECS, (allow == Allow::Yes) as i64, site_lang],
        ).map_err(|e| err(500, &e.to_string()))?;
        if allow == Allow::No {
            // an access request the owner can approve (GET api/readers)
            let pending: i64 = db.query_row("SELECT COUNT(*) FROM readers WHERE status = 'pending'", [], |r| r.get(0)).unwrap_or(0);
            if pending < MAX_PENDING {
                let _ = db.execute("INSERT OR IGNORE INTO readers(email, name, status, invited_by, created, updated) VALUES (?1,?2,'pending','self',?3,?3)", rusqlite::params![email, name, now]);
            }
        }
        allow == Allow::Yes
    };
    if ok {
        let title = app.config()["title"].as_str().unwrap_or("fernscout-mini").to_string();
        let link = format!("{}?signin={link_tok}", link_base(&app, &headers));
        let (subject, body) = signin_text(&lang, &title, &name, &code, &link);
        let a = app.clone();
        // in the background: the answer takes the same time whether or not a mail goes out
        tokio::task::spawn_blocking(move || {
            if let Err(e) = a.mailer.send(Mail { to: email, subject, body, ..Default::default() }) {
                eprintln!("sign-in mail failed: {e}");
            }
        });
    }
    Ok(json(json!({"sent": true, "expiresIn": CODE_SECS})))
}

/// Code or link accepted: mark used, make the reader active, open a session.
/// `sid` is made before the db lock is taken (no file access while holding it).
pub(crate) fn finish(app: &App, db: &rusqlite::Connection, email: &str, name: &str, sid: String) -> Res {
    let now = now_secs();
    // the language of the newest sign-in request (the site's language at that moment)
    let lang: Option<String> = db.query_row("SELECT lang FROM signin_codes WHERE email = ?1 AND lang IS NOT NULL ORDER BY id DESC LIMIT 1", [email], |r| r.get(0)).ok();
    db.execute("UPDATE signin_codes SET used = 1 WHERE email = ?1", [email]).map_err(|e| err(500, &e.to_string()))?;
    let by = if invited(app, email) { "owner" } else { "self" };
    // the name the reader typed is a change like the owner's rename: the newer one wins (contacts sync)
    db.execute(
        "INSERT INTO readers(email, name, status, invited_by, created, last_seen, first_signin, last_signin, updated) VALUES (?1,?2,'active',?4,?3,?3,?3,?3,?3)
         ON CONFLICT(email) DO UPDATE SET updated = CASE WHEN name <> excluded.name OR status <> 'active' THEN excluded.updated ELSE updated END,
           name = excluded.name, status = 'active', last_seen = excluded.last_seen, first_signin = COALESCE(first_signin, excluded.first_signin), last_signin = excluded.last_signin",
        rusqlite::params![email, name, now, by],
    ).map_err(|e| err(500, &e.to_string()))?;
    let id: i64 = db.query_row("SELECT id FROM readers WHERE email = ?1", [email], |r| r.get(0)).map_err(|e| err(500, &e.to_string()))?;
    if let Some(l) = lang {
        // a new language is a change like a rename (contacts sync: the newer one wins)
        db.execute("UPDATE readers SET lang = ?1, updated = ?2 WHERE id = ?3 AND (lang IS NULL OR lang <> ?1)", rusqlite::params![l, now, id]).map_err(|e| err(500, &e.to_string()))?;
    }
    let days = session_days(app);
    let exp = now + days * 86400;
    db.execute("INSERT INTO sessions(id, reader_id, created, expires) VALUES (?1,?2,?3,?4)", rusqlite::params![sid, id, now, exp]).map_err(|e| err(500, &e.to_string()))?;
    let tok = sign_session(&app.secret, &sid, exp);
    let mut r = json(json!({"token": tok, "name": name, "email": email, "expires": exp}));
    r.headers_mut().insert(header::SET_COOKIE, cookie(app, &tok, days * 86400).parse().unwrap());
    Ok(r)
}

/// POST api/auth/verify {email, code}
pub async fn verify(State(app): S, headers: HeaderMap, ext: Extensions, Json(b): Json<Value>) -> Res {
    let ip = client_ip(&app, &headers, &ext);
    ip_check(&app, &ip)?;
    let r = verify_inner(&app, &b);
    if r.is_err() {
        ip_hit(&app, &ip);
    }
    r
}

fn verify_inner(app: &App, b: &Value) -> Res {
    let email = norm_email(&b["email"]).ok_or_else(|| err(400, "a valid e-mail address is required"))?;
    let code: String = b["code"].as_str().map(|s| s.chars().filter(|c| !c.is_whitespace()).collect()).or_else(|| b["code"].as_u64().map(|n| format!("{n:06}"))).unwrap_or_default();
    let wrong = || err(401, "wrong or expired code");
    let sid = hex::encode(random_bytes(16));
    let want = code_hash(&app.secret, &email, &code);
    let db = app.db.lock().unwrap();
    // every open code of this address counts (a second request does not void the first mail)
    let rows: Vec<(i64, String, String, i64)> = {
        let mut st = db.prepare("SELECT id, name, code_hash, mailed FROM signin_codes WHERE email = ?1 AND used = 0 AND expires > ?2 AND tries < ?3 ORDER BY id DESC").map_err(|e| err(500, &e.to_string()))?;
        let v = st.query_map(rusqlite::params![email, now_secs(), TRIES_PER_CODE], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))).map_err(|e| err(500, &e.to_string()))?.flatten().collect();
        v
    };
    let hit = rows.iter().filter(|r| ct_eq(&r.2, &want)).find(|r| r.3 == 1 && code.len() == 6).map(|r| r.1.clone());
    match hit {
        Some(name) if allowed(app, &db, &email) == Allow::Yes => finish(app, &db, &email, &name, sid),
        _ => {
            // a wrong try counts against every open code; the mailed links stay usable
            for r in &rows {
                let _ = db.execute("UPDATE signin_codes SET tries = tries + 1 WHERE id = ?1", [r.0]);
            }
            Err(wrong())
        }
    }
}

/// POST api/auth/link {token}: the token from the mailed link (…/?signin=<token>). The page posts it, so mail
/// scanners that open links do not use it up.
pub async fn link(State(app): S, headers: HeaderMap, ext: Extensions, Json(b): Json<Value>) -> Res {
    let ip = client_ip(&app, &headers, &ext);
    ip_check(&app, &ip)?;
    let r = link_inner(&app, &b);
    if r.is_err() {
        ip_hit(&app, &ip);
    }
    r
}

fn link_inner(app: &App, b: &Value) -> Res {
    let tok = b["token"].as_str().unwrap_or("").trim().to_string();
    let bad = || err(401, "link expired or already used");
    if tok.is_empty() || tok.len() > 200 {
        return Err(bad());
    }
    let sid = hex::encode(random_bytes(16));
    let db = app.db.lock().unwrap();
    // wrong code tries do not touch the link: its token is long enough on its own
    let row: Option<(String, String)> = db
        .query_row(
            "SELECT email, name FROM signin_codes WHERE link_hash = ?1 AND used = 0 AND mailed = 1 AND expires > ?2",
            rusqlite::params![sha_hex(tok.as_bytes()), now_secs()],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .ok();
    let Some((email, name)) = row else { return Err(bad()) };
    if allowed(app, &db, &email) != Allow::Yes {
        return Err(bad());
    }
    finish(app, &db, &email, &name, sid)
}

/// GET api/me: {signedIn:true,name,email,expires} | {signedIn:false[,expired:true,name,email]} + how sign-in works.
pub async fn me(State(app): S, headers: HeaderMap, Query(q): Q) -> Res {
    let allow = allow_mode(&app);
    if let Some(r) = reader(&app, &headers, &q) {
        return Ok(json(json!({"signedIn": true, "name": r.name, "email": r.email, "allow": allow})));
    }
    // a session that ran out: the page greets the reader by name and offers a new link
    let expired = token_from(&headers, &q).and_then(|t| verify_session(&app.secret, &t)).and_then(|(sid, _)| {
        let db = app.db.lock().unwrap();
        db.query_row(
            "SELECT r.name, r.email FROM sessions s JOIN readers r ON r.id = s.reader_id WHERE s.id = ?1 AND s.expires <= ?2 AND r.status = 'active'",
            rusqlite::params![sid, now_secs()],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
        ).ok()
    });
    Ok(json(match expired {
        Some((name, email)) => json!({"signedIn": false, "expired": true, "name": name, "email": email, "allow": allow}),
        None => json!({"signedIn": false, "allow": allow}),
    }))
}

/// POST api/auth/signout: ends this session.
pub async fn signout(State(app): S, headers: HeaderMap, Query(q): Q) -> Res {
    if let Some((sid, _)) = token_from(&headers, &q).and_then(|t| verify_session(&app.secret, &t)) {
        let _ = app.db.lock().unwrap().execute("DELETE FROM sessions WHERE id = ?1", [sid]);
    }
    let mut r: Response = json(json!({"signedIn": false}));
    r.headers_mut().insert(header::SET_COOKIE, cookie(&app, "", 0).parse().unwrap());
    Ok(r)
}

// ---------- owner: readers (sync token) ----------

/// GET api/readers (sync token): every reader with status active | pending (asked for access) | removed.
pub async fn readers_list(State(app): S, headers: HeaderMap, Query(q): Q) -> Res {
    need(&app.sync_token, &headers, &q)?;
    let db = app.db.lock().unwrap();
    let mut st = db
        .prepare("SELECT r.email, r.name, r.status, r.created, r.last_seen, (SELECT COUNT(*) FROM sessions s WHERE s.reader_id = r.id AND s.expires > ?1), r.invited_by, r.first_signin, r.last_signin, r.updated FROM readers r ORDER BY r.created")
        .map_err(|e| err(500, &e.to_string()))?;
    let rows: Vec<Value> = st
        .query_map([now_secs()], |r| {
            Ok(json!({"email": r.get::<_, String>(0)?, "name": r.get::<_, String>(1)?, "status": r.get::<_, String>(2)?, "created": r.get::<_, i64>(3)?, "lastSeen": r.get::<_, Option<i64>>(4)?, "sessions": r.get::<_, i64>(5)?,
                "invitedBy": r.get::<_, String>(6)?, "firstSignIn": r.get::<_, Option<i64>>(7)?, "lastSignIn": r.get::<_, Option<i64>>(8)?, "updated": r.get::<_, i64>(9)?}))
        })
        .map_err(|e| err(500, &e.to_string()))?
        .flatten()
        .collect();
    Ok(json(json!({"allow": allow_mode(&app), "readers": rows})))
}

/// POST api/readers/approve {email, name?} (sync token): lets an address sign in (e.g. a pending request).
pub async fn readers_approve(State(app): S, headers: HeaderMap, Query(q): Q, Json(b): Json<Value>) -> Res {
    need(&app.sync_token, &headers, &q)?;
    let email = norm_email(&b["email"]).ok_or_else(|| err(400, "a valid e-mail address is required"))?;
    let name = clean_name(&b["name"]);
    let db = app.db.lock().unwrap();
    db.execute(
        "INSERT INTO readers(email, name, status, approved, invited_by, created, updated) VALUES (?1, ?2, 'active', 1, 'owner', ?3, ?3) ON CONFLICT(email) DO UPDATE SET status = 'active', approved = 1, invited_by = 'owner', name = CASE WHEN ?2 = '' THEN name ELSE ?2 END, updated = ?3",
        rusqlite::params![email, name, now_secs()],
    ).map_err(|e| err(500, &e.to_string()))?;
    Ok(json(json!({"email": email, "status": "active"})))
}

/// DELETE api/readers/<email> (sync token): the reader can no longer sign in; their sessions end now.
pub async fn readers_remove(State(app): S, Path(email): Path<String>, headers: HeaderMap, Query(q): Q) -> Res {
    need(&app.sync_token, &headers, &q)?;
    let email = norm_email(&json!(email)).ok_or_else(|| err(400, "a valid e-mail address is required"))?;
    let db = app.db.lock().unwrap();
    db.execute(
        "INSERT INTO readers(email, name, status, invited_by, created, updated) VALUES (?1, '', 'removed', 'owner', ?2, ?2) ON CONFLICT(email) DO UPDATE SET status = 'removed', approved = 0, updated = ?2",
        rusqlite::params![email, now_secs()],
    ).map_err(|e| err(500, &e.to_string()))?;
    let ended = db.execute("DELETE FROM sessions WHERE reader_id = (SELECT id FROM readers WHERE email = ?1)", [&email]).map_err(|e| err(500, &e.to_string()))?;
    db.execute("UPDATE signin_codes SET used = 1 WHERE email = ?1", [&email]).map_err(|e| err(500, &e.to_string()))?;
    Ok(json(json!({"email": email, "status": "removed", "sessionsEnded": ended})))
}
