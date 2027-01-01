//! Shared MCP servers with one sign-in of the relay admin (ORCH-5190, contracts/mcp-shared.md; admin routes in
//! relay-api.md "Shared MCP servers"). Here: the servers, their one sign-in (a fixed key or a team account), which
//! workspaces are ticked, renewal and Sign out. Its tools are in mcptools.rs, passing calls on in mcpcall.rs.
//!
//! - A new server is off until the admin turns it on. Its own tables: nothing a group or a link gives reaches them.
//! - At rest the sign-in and the client are sealed with the master key, the AAD names the server AND its address: a
//!   sign-in moved to another server or address does not open.
//! - A sign-in under way lives in memory only. Nothing is kept before the admin said yes to the account.
//! - No secret, address or word of the other side in a log line, a history line, an answer or an error.
use crate::api::parse_body;
use crate::auth;
use crate::crypto::{self, Key};
use crate::error::*;
use crate::mcpauth::{self as mauth, Client, Fail, Place, Renewal, Tokens};
use crate::mcpclient::TEAM;
use crate::mcpnet::{check, Https, Web};
use crate::state::AppState;
use crate::store;
use crate::util::*;
use axum::body::Bytes;
use axum::extract::{Path, Query, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::routing::{get, post, put};
use axum::{Json, Router};
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::sync::Notify;

/// How long a sign-in may take, as at the return page.
const WAIT: Duration = crate::mcpreturn::WAIT;
const SERVERS_MAX: i64 = 100;
/// A shorter key cannot be told apart from ordinary words when it is taken out of an answer (contract 4.4).
pub(crate) const KEY_MIN: usize = 16;
const KEY_MAX: usize = 4096;
/// A sign-in that ends this soon is renewed before it is used.
const SOON: i64 = 60;
/// The background look renews this much earlier, so a call seldom waits for it.
const EARLY: i64 = 300;
/// After a renewal that did not get through, and between two renewals because a server said `401`.
const PAUSE: i64 = 60;
/// An earlier sign-in that did not say when it ends is still taken out of answers this long.
const OLD_SECS: i64 = 86_400;
const OLD_MAX: usize = 20;
/// The same for the renewal right of a sign-in that was replaced but could not be cancelled yet: those live long.
const RIGHT_SECS: i64 = 90 * 86_400;

/// Headers a fixed key may not use: the relay or the connection sets them.
const TAKEN: [&str; 20] = [
    "accept",
    "accept-encoding",
    "cache-control",
    "connection",
    "cookie",
    "expect",
    "forwarded",
    "host",
    "keep-alive",
    "last-event-id",
    "origin",
    "range",
    "referer",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "user-agent",
    "via",
    "set-cookie",
];

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS mcp_shared(name TEXT PRIMARY KEY, label TEXT NOT NULL, url TEXT NOT NULL,
            is_on INTEGER NOT NULL DEFAULT 0, signin BLOB, signin_id TEXT, ends_at INTEGER, ended_at INTEGER,
            client BLOB, updated_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS mcp_shared_ws(name TEXT NOT NULL, ws TEXT NOT NULL, at INTEGER NOT NULL,
            PRIMARY KEY(name, ws));",
    )?;
    crate::mcptools::init(c)?;
    crate::mcpcall::init(c)
}

// ---------- what is kept ----------

/// The one sign-in of a server, sealed. No `Debug`.
#[derive(Clone, Serialize, Deserialize)]
#[serde(tag = "how", rename_all = "lowercase")]
enum Kept {
    Key { header: String, key: String },
    Account(Box<Account>),
}

#[derive(Clone, Serialize, Deserialize)]
struct Account {
    access: String,
    renewal: Option<String>,
    ends_at: Option<i64>,
    account: Option<String>,
    with: Renewal,
    /// earlier sign-ins and renewal rights that may still work, each with the time it surely does not
    old: Vec<(String, i64)>,
}

struct Server {
    name: String,
    url: String,
    on: bool,
    signin: Option<Vec<u8>>,
    signin_id: Option<String>,
    client: Option<Vec<u8>>,
}

fn aad(what: &str, name: &str, url: &str) -> String {
    format!("mcpshared-{what}:{name}:{url}")
}

pub(crate) fn seal<T: Serialize>(key: &Key, what: &str, name: &str, url: &str, v: &T) -> Vec<u8> {
    let plain = serde_json::to_vec(v).unwrap_or_default();
    crypto::seal(key, &aad(what, name, url), &plain)
}

pub(crate) fn open<T: serde::de::DeserializeOwned>(
    key: &Key,
    what: &str,
    name: &str,
    url: &str,
    blob: &[u8],
) -> Option<T> {
    serde_json::from_slice(&crypto::open(key, &aad(what, name, url), blob)?).ok()
}

impl Server {
    fn kept(&self, key: &Key) -> Option<Kept> {
        open(key, "signin", &self.name, &self.url, self.signin.as_ref()?)
    }
    fn client(&self, key: &Key) -> Option<Client> {
        open(key, "client", &self.name, &self.url, self.client.as_ref()?)
    }
}

fn read(c: &Connection, name: &str) -> rusqlite::Result<Option<Server>> {
    c.query_row(
        "SELECT name,url,is_on,signin,signin_id,client FROM mcp_shared WHERE name=?1",
        [name],
        |r| {
            Ok(Server {
                name: r.get(0)?,
                url: r.get(1)?,
                on: r.get(2)?,
                signin: r.get(3)?,
                signin_id: r.get(4)?,
                client: r.get(5)?,
            })
        },
    )
    .optional()
}

fn must(c: &Connection, name: &str) -> Res<Server> {
    read(c, name)?.ok_or_else(|| not_found("No such server."))
}

/// True when a server with a team sign-in has this name (contract section 1: a name is taken once).
pub fn has(c: &Connection, name: &str) -> rusqlite::Result<bool> {
    c.query_row(
        "SELECT EXISTS(SELECT 1 FROM mcp_shared WHERE name=?1)",
        [name],
        |r| r.get(0),
    )
}

/// True when the admin set up any: without one the relay shows no description of itself for them.
pub fn any(c: &Connection) -> bool {
    c.query_row("SELECT EXISTS(SELECT 1 FROM mcp_shared)", [], |r| r.get(0))
        .unwrap_or(false)
}

/// The workspaces the admin ticked for `name`; the only thing that gives access.
pub fn ticked(c: &Connection, name: &str) -> rusqlite::Result<Vec<String>> {
    c.prepare("SELECT ws FROM mcp_shared_ws WHERE name=?1 ORDER BY ws")?
        .query_map([name], |r| r.get(0))?
        .collect()
}

pub fn is_ticked(c: &Connection, name: &str, ws: &str) -> rusqlite::Result<bool> {
    c.query_row(
        "SELECT EXISTS(SELECT 1 FROM mcp_shared_ws WHERE name=?1 AND ws=?2)",
        [name, ws],
        |r| r.get(0),
    )
}

/// The refresh field `mcp_shared` (contract section 1): the servers ticked for this workspace, and only their labels.
pub fn for_ws(c: &Connection, ws: &str) -> rusqlite::Result<Value> {
    let rows: Vec<(String, String)> = c
        .prepare(
            "SELECT s.name,s.label FROM mcp_shared s JOIN mcp_shared_ws w ON w.name=s.name
             WHERE w.ws=?1 ORDER BY s.name",
        )?
        .query_map([ws], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<Result<_, _>>()?;
    let one = |(n, l): (String, String)| (n, json!({ "label": l }));
    Ok(Value::Object(rows.into_iter().map(one).collect()))
}

/// The address and the sign-in kept now, if there is such a server.
pub(crate) fn place(
    c: &Connection,
    name: &str,
) -> rusqlite::Result<Option<(String, Option<String>)>> {
    c.query_row(
        "SELECT url,signin_id FROM mcp_shared WHERE name=?1",
        [name],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )
    .optional()
}

/// A workspace that is deleted, unlinked or linked again has no tick any more. Whoever calls this calls
/// `mcpcall::look_again` after the commit, so that calls under way end too.
pub fn forget_ws(c: &Connection, ws: &str) -> rusqlite::Result<()> {
    c.execute("DELETE FROM mcp_shared_ws WHERE ws=?1", [ws])
        .map(|_| ())
}

fn list(c: &Connection, key: &Key) -> rusqlite::Result<Value> {
    let names: Vec<(String, String, Option<i64>, i64)> = c
        .prepare("SELECT name,label,ended_at,updated_at FROM mcp_shared ORDER BY name")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?
        .collect::<Result<_, _>>()?;
    let mut items = vec![];
    for (name, label, ended, updated) in names {
        let Some(s) = read(c, &name)? else { continue };
        let kept = s.kept(key);
        let mut v = json!({"name": name, "label": label, "url": s.url, "on": s.on, "updated_at": updated,
            "workspaces": ticked(c, &name)?, "signed_in": "no", "own_client": null,
            "tools": crate::mcptools::summary(c, key, &name, &s.url)?});
        if let Some(cl) = s.client(key).filter(|cl| cl.how == "own") {
            v["own_client"] = json!({"id": cl.id, "issuer": cl.issuer});
        }
        match kept {
            Some(Kept::Key { header, .. }) => {
                v["signed_in"] = "key".into();
                v["header"] = header.into();
            }
            Some(Kept::Account(a)) => {
                v["signed_in"] = "account".into();
                v["account"] = a.account.into();
                v["signs_in_at"] = a.with.client.issuer.into();
                v["renews"] = a.renewal.is_some().into();
                v["ends_at"] = a.ends_at.into();
            }
            // it ended, or it was kept with another master key
            None if ended.is_some() || s.signin.is_some() => v["signed_in"] = "ended".into(),
            None => {}
        }
        items.push(v);
    }
    Ok(json!({ "items": items }))
}

pub(crate) fn say(c: &Connection, who: &str, what: &str) {
    crate::webapp::history(c, "mcp", who, what);
}

/// Forget the sign-in of `name`; what was kept, for the sign-in server to cancel. `ended`: the relay did it.
fn drop_signin(
    c: &Connection,
    key: &Key,
    s: &Server,
    ended: bool,
) -> rusqlite::Result<Option<Kept>> {
    c.execute(
        "UPDATE mcp_shared SET signin=NULL, signin_id=NULL, ends_at=NULL, ended_at=?2 WHERE name=?1",
        params![s.name, ended.then(now)],
    )?;
    Ok(s.kept(key))
}

/// The kept sign-in that stands on the same grant as `a`, if any: many services cancel all of one account and client
/// together, so the relay asks for it by itself only when nothing it still uses would end with it.
fn same_grant(c: &Connection, key: &Key, a: &Account) -> Option<(Server, Account)> {
    let names: Vec<String> = c
        .prepare("SELECT name FROM mcp_shared WHERE signin IS NOT NULL ORDER BY name")
        .and_then(|mut st| st.query_map([], |r| r.get(0))?.collect())
        .unwrap_or_default();
    names.iter().find_map(|n| {
        let s = read(c, n).ok().flatten()?;
        let Some(Kept::Account(k)) = s.kept(key) else {
            return None;
        };
        let (one, two) = (&k.with.client, &a.with.client);
        let same = one.issuer == two.issuer
            && one.id == two.id
            && (k.account.is_none() || a.account.is_none() || k.account == a.account);
        same.then_some((s, *k))
    })
}

impl Account {
    fn new(t: mauth::Tokens, with: Renewal) -> Account {
        Account {
            access: t.access,
            renewal: t.renewal,
            ends_at: t.ends_at,
            account: t.account,
            with,
            old: vec![],
        }
    }

    /// Remember earlier ones that may still work; over the limit those go first that end first.
    fn add_old(&mut self, more: Vec<(String, i64)>) {
        let at = now();
        for o in more {
            if !self.old.iter().any(|k| k.0 == o.0) {
                self.old.push(o);
            }
        }
        self.old.retain(|o| o.1 > at);
        self.old.sort_by_key(|o| o.1);
        let over = self.old.len().saturating_sub(OLD_MAX);
        self.old.drain(..over);
    }

    /// Everything of this sign-in that may still work, for `add_old` of the one that takes its place.
    fn all(self) -> Vec<(String, i64)> {
        let mut v = self.old;
        v.push((self.access, self.ends_at.unwrap_or(now() + OLD_SECS)));
        v.extend(self.renewal.map(|r| (r, now() + RIGHT_SECS)));
        v
    }
}

// ---------- in memory ----------

#[derive(Default)]
pub struct Live {
    /// the sign-in under way, one per server
    open: Mutex<HashMap<String, Pending>>,
    moved: Notify,
    /// one renewal at a time per server
    lanes: Mutex<HashMap<String, Arc<tokio::sync::Mutex<Lane>>>>,
    /// tests put a fake outside in
    pub web: Mutex<Option<Arc<dyn Web>>>,
    /// the same for passing calls on
    pub dial: Mutex<Option<Arc<dyn crate::mcpwire::Dial>>>,
    /// when the relay last tried its daily look at a server's tools
    pub looked: Mutex<HashMap<String, i64>>,
    /// calls and sessions under way (mcpcall.rs)
    pub calls: crate::mcpcall::Live,
}

#[derive(Default)]
struct Lane {
    /// the sign-in the times below are about: a new one starts fresh
    signin_id: String,
    /// no renewal before this time
    again_at: i64,
    /// the last renewal because the server said `401`
    asked_at: i64,
    /// the admin was told that the server does not take this sign-in
    told: bool,
}

struct Pending {
    /// only the browser tab that started it knows this
    id: String,
    url: String,
    state: String,
    verifier: String,
    place: Place,
    client: Client,
    until: Instant,
    step: Step,
}

enum Step {
    /// the person is at the sign-in page
    Out,
    /// the code is being exchanged
    Busy,
    /// signed in, waits for the admin's yes to the account
    Ask(Tokens),
    Failed(String),
}

impl Live {
    fn web(&self) -> Arc<dyn Web> {
        let set = self.web.lock().unwrap().clone();
        set.unwrap_or_else(|| Arc::new(Https))
    }

    fn lane(&self, name: &str) -> Arc<tokio::sync::Mutex<Lane>> {
        let mut m = self.lanes.lock().unwrap();
        m.entry(name.into()).or_default().clone()
    }

    /// Tests only: as if the minute between two renewals were over.
    pub fn forget_pauses(&self) {
        self.lanes.lock().unwrap().clear();
    }

    /// Do something with the sign-in under way that has this id; `None` when there is none.
    fn with<T>(&self, name: &str, id: &str, f: impl FnOnce(&mut Pending) -> T) -> Option<T> {
        let mut m = self.open.lock().unwrap();
        let p = m.get_mut(name)?;
        (ct_eq(&p.id, id) && p.until > Instant::now()).then(|| f(p))
    }

    /// Take it out: only the one with `id` when that is given.
    fn take(&self, name: &str, id: Option<&str>) -> Option<Pending> {
        let mut m = self.open.lock().unwrap();
        if id.is_some_and(|id| !m.get(name).is_some_and(|p| ct_eq(&p.id, id))) {
            return None;
        }
        m.remove(name)
    }
}

/// End a sign-in under way. One that already has an account is cancelled at the sign-in server too.
fn end_pending(app: &AppState, name: &str, id: Option<&str>) -> bool {
    let p = app.mcp_shared.take(name, id);
    end_taken(app, p)
}

/// The same for one already taken out. Whoever changes what is kept takes it out while still holding the database, as
/// the admin's yes does (`admin_yes`): a yes at the same moment comes wholly before or is refused, so it never
/// brings a sign-in back after Sign out.
fn end_taken(app: &AppState, p: Option<Pending>) -> bool {
    let Some(p) = p else {
        return false;
    };
    app.mcp_returns
        .drop_one(TEAM, &sha256_hex(p.state.as_bytes()));
    app.mcp_shared.moved.notify_waiters();
    let with = mauth::renewal_of(&p.place, &p.client);
    if let Step::Ask(t) = p.step {
        let_go(app, Account::new(t, with));
    }
    true
}

/// Cancel a sign-in the relay does not keep, in the background. When one it keeps would end with it, that one takes it
/// over instead: its Sign out cancels both, and until then it is taken out of answers too.
fn let_go(app: &AppState, a: Account) {
    {
        let c = app.db.lock().unwrap();
        if let Some((s, mut kept)) = same_grant(&c, &app.key, &a) {
            kept.add_old(a.all());
            let blob = seal(
                &app.key,
                "signin",
                &s.name,
                &s.url,
                &Kept::Account(Box::new(kept)),
            );
            if let Err(e) = c.execute(
                "UPDATE mcp_shared SET signin=?2 WHERE name=?1",
                params![s.name, blob],
            ) {
                tracing::error!(
                    "an earlier sign-in of the shared MCP server {} could not be remembered: {e}",
                    s.name
                );
            }
            return;
        }
    }
    let web = app.mcp_shared.web();
    tokio::spawn(async move {
        mauth::take_back(&*web, &a.with, &a.access, a.renewal.as_deref()).await;
        take_back_old(&*web, &a).await;
    });
}

fn let_go_kept(app: &AppState, kept: Option<Kept>) {
    if let Some(Kept::Account(a)) = kept {
        let_go(app, *a);
    }
}

/// Earlier sign-ins and renewal rights that may still work are cancelled too.
async fn take_back_old(web: &dyn Web, a: &Account) {
    for (t, _) in a.old.iter().filter(|o| o.1 > now()) {
        mauth::take_back_one(web, &a.with, t, None).await;
    }
}

// ---------- the sign-in for a call (ORCH-5191 uses these) ----------

/// The header a call to the real server gets. No `Debug`.
#[derive(Clone)]
pub struct Access {
    pub header: String,
    pub value: String,
    /// which sign-in this is: another one after Sign out, another account or a new key
    pub signin_id: String,
}

impl Access {
    /// The secret alone.
    pub(crate) fn bare(&self) -> &str {
        self.value.strip_prefix("Bearer ").unwrap_or(&self.value)
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Why {
    NotThere,
    Stopped,
    SigninNeeded,
    Unreachable,
}

/// After the real server said `401` (contract 4.2).
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum After401 {
    Renewed,
    SigninNeeded,
    Unreachable,
}

fn bearer(token: &str, id: &str) -> Access {
    Access {
        header: "authorization".into(),
        value: format!("Bearer {token}"),
        signin_id: id.into(),
    }
}

/// What is kept now, also of a server that is off: the access, and the account when it is one.
fn now_kept(app: &AppState, name: &str) -> Result<(Access, Option<Account>), Why> {
    let c = app.db.lock().unwrap();
    let s = read(&c, name).map_err(|e| {
        tracing::error!("shared MCP server {name} cannot be read: {e}");
        Why::Unreachable
    })?;
    let s = s.ok_or(Why::NotThere)?;
    let id = s.signin_id.clone().unwrap_or_default();
    match s.kept(&app.key) {
        None => Err(Why::SigninNeeded),
        Some(Kept::Key { header, key }) if header == "authorization" => {
            Ok((bearer(&key, &id), None))
        }
        Some(Kept::Key { header, key }) => Ok((
            Access {
                header,
                value: key,
                signin_id: id,
            },
            None,
        )),
        Some(Kept::Account(a)) => Ok((bearer(&a.access, &id), Some(*a))),
    }
}

/// The sign-in for one call, renewed first when it is about to end.
pub async fn access(app: &AppState, name: &str) -> Result<Access, Why> {
    let on = read(&app.db.lock().unwrap(), name).map(|s| s.map(|s| s.on));
    match on {
        Ok(Some(true)) => access_even_off(app, name).await,
        Ok(Some(false)) => Err(Why::Stopped),
        Ok(None) => Err(Why::NotThere),
        Err(_) => Err(Why::Unreachable),
    }
}

/// The same for the admin's look at the tools, which comes before a new server is turned on.
pub(crate) async fn access_even_off(app: &AppState, name: &str) -> Result<Access, Why> {
    let (now_good, account) = now_kept(app, name)?;
    // one that cannot be renewed is used until it really ends
    let early = if account.as_ref().is_some_and(|a| a.renewal.is_some()) {
        SOON
    } else {
        0
    };
    let ends = account.and_then(|a| a.ends_at);
    if ends.is_none_or(|t| t > now() + early) {
        return Ok(now_good);
    }
    match renew(app, name, now_good.clone(), false).await {
        // it still works for a moment: better than no call at all
        Err(Why::Unreachable) if ends.is_some_and(|t| t > now() + 5) => Ok(now_good),
        other => other,
    }
}

/// The real server answered `401` to `used`: renew, at most once a minute per server.
pub async fn after_401(app: &AppState, name: &str, used: Access) -> After401 {
    match renew(app, name, used, true).await {
        Ok(_) => After401::Renewed,
        Err(Why::SigninNeeded) => After401::SigninNeeded,
        Err(_) => After401::Unreachable,
    }
}

/// Every text that must not stand in an answer of this server (contract 4.4), the longest first.
pub fn hidden(app: &AppState, name: &str) -> Vec<String> {
    let c = app.db.lock().unwrap();
    let Some(s) = read(&c, name).ok().flatten() else {
        return vec![];
    };
    let mut out = match s.kept(&app.key) {
        None => vec![],
        Some(Kept::Key { key, .. }) => vec![key],
        Some(Kept::Account(a)) => {
            let old = a.old.into_iter().filter(|(_, t)| *t > now()).map(|o| o.0);
            let mut v = vec![a.access];
            v.extend(a.renewal);
            v.extend(a.with.client.secret);
            v.extend(old);
            v
        }
    };
    out.sort_by_key(|s| std::cmp::Reverse(s.len()));
    out.dedup();
    out
}

/// Take every one of these texts out of all names, texts and numbers of `v` (contract 4.4). The longest goes first, so none
/// leaves a part of another one behind.
pub(crate) fn hide(v: &mut Value, secrets: &[String]) {
    let mut by_len: Vec<&str> = secrets.iter().map(String::as_str).collect();
    by_len.retain(|s| !s.is_empty());
    by_len.sort_by_key(|s| std::cmp::Reverse(s.len()));
    hide_in(v, &by_len);
}

fn hide_in(v: &mut Value, secrets: &[&str]) {
    let clean = |t: &mut String| {
        for s in secrets {
            if t.contains(s) {
                *t = t.replace(s, mauth::HIDDEN);
            }
        }
    };
    match v {
        Value::String(t) => clean(t),
        Value::Array(a) => a.iter_mut().for_each(|x| hide_in(x, secrets)),
        Value::Object(o) => {
            let odd = |k: &String| secrets.iter().any(|s| k.contains(s));
            if o.keys().any(odd) {
                let all = std::mem::take(o).into_iter();
                *o = all
                    .map(|(mut k, x)| {
                        clean(&mut k);
                        (k, x)
                    })
                    .collect();
            }
            o.values_mut().for_each(|x| hide_in(x, secrets));
        }
        // a fixed key may be digits alone
        Value::Number(n) => {
            let mut t = n.to_string();
            clean(&mut t);
            if t.contains(mauth::HIDDEN) {
                *v = Value::String(t);
            }
        }
        _ => {}
    }
}

/// Renews on a task of its own: it finishes also when the helper that caused it is gone.
async fn renew(app: &AppState, name: &str, used: Access, asked: bool) -> Result<Access, Why> {
    let (app, name) = (app.clone(), name.to_string());
    let job = tokio::spawn(async move { renew_now(&app, &name, used, asked).await });
    job.await.unwrap_or(Err(Why::Unreachable))
}

async fn renew_now(app: &AppState, name: &str, used: Access, asked: bool) -> Result<Access, Why> {
    now_kept(app, name)?; // no lane for a name that is no server
    let lane = app.mcp_shared.lane(name);
    let mut lane = lane.lock().await;
    let (current, account) = now_kept(app, name)?;
    if lane.signin_id != current.signin_id {
        *lane = Lane {
            signin_id: current.signin_id.clone(),
            ..Default::default()
        };
    }
    // somebody else renewed it, or signed in again, while this one waited
    if current.value != used.value {
        return Ok(current);
    }
    let Some(mut a) = account else {
        tell_refused(app, name, &mut lane);
        return Err(Why::SigninNeeded); // a fixed key cannot be renewed
    };
    if asked {
        if now() < lane.asked_at + PAUSE {
            tell_refused(app, name, &mut lane);
            return Err(Why::SigninNeeded); // refused right after a renewal
        }
        lane.asked_at = now();
    }
    if now() < lane.again_at {
        return Err(Why::Unreachable);
    }
    let over = a.ends_at.is_some_and(|t| t <= now());
    let Some(right) = a.renewal.clone() else {
        if over {
            ended(app, name, &current.signin_id, false);
        } else {
            tell_refused(app, name, &mut lane);
        }
        return Err(Why::SigninNeeded); // one `401` alone does not throw away what may still work
    };
    let web = app.mcp_shared.web();
    let t = match mauth::renew(&*web, &a.with, &right).await {
        Ok(t) => t,
        Err(f) if gives_up(&f, &a.with.client, over) => {
            ended(app, name, &current.signin_id, f == Fail::UnknownClient);
            return Err(Why::SigninNeeded);
        }
        Err(_) => {
            tracing::warn!("the sign-in of the shared MCP server {name} could not be renewed now");
            lane.again_at = now() + PAUSE;
            return Err(Why::Unreachable);
        }
    };
    let mut old = vec![(a.access.clone(), a.ends_at.unwrap_or(now() + OLD_SECS))];
    if t.renewal.as_ref().is_some_and(|n| *n != right) {
        old.push((right, now() + OLD_SECS));
    }
    a.add_old(old);
    a.access = t.access;
    a.ends_at = t.ends_at;
    a.renewal = t.renewal.or(a.renewal);
    match save_renewed(app, name, &current.signin_id, &a) {
        Ok(true) => Ok(bearer(&a.access, &current.signin_id)),
        // signed out, another account or another address meanwhile: this one must not live on
        Ok(false) => {
            let_go_kept(app, Some(Kept::Account(Box::new(a))));
            now_kept(app, name).map(|(now_good, _)| now_good)
        }
        Err(e) => {
            tracing::error!(
                "the renewed sign-in of the shared MCP server {name} could not be kept: {e}"
            );
            lane.again_at = now() + PAUSE;
            Err(Why::Unreachable)
        }
    }
}

/// The notice for the admin, once per sign-in: the server refuses it although it was just renewed or cannot be.
fn tell_refused(app: &AppState, name: &str, lane: &mut Lane) {
    if !std::mem::replace(&mut lane.told, true) {
        say(
            &app.db.lock().unwrap(),
            "relay",
            &format!("The shared server {name} does not accept its sign-in: sign in again"),
        );
    }
}

/// Whether a renewal that failed is the end. A plain "no" and a service that could not read the relay's description
/// may pass, so they count only once the sign-in itself has ended; trouble on the way never does.
fn gives_up(f: &Fail, client: &Client, over: bool) -> bool {
    match f {
        Fail::Ended => true,
        Fail::UnknownClient => over || client.how != "described",
        Fail::No(_) => over,
        Fail::Later(_) => false,
    }
}

/// Keep a renewed sign-in, only in the place of the one it came from.
fn save_renewed(app: &AppState, name: &str, id: &str, a: &Account) -> rusqlite::Result<bool> {
    let c = app.db.lock().unwrap();
    let Some(s) = read(&c, name)?.filter(|s| s.signin_id.as_deref() == Some(id)) else {
        return Ok(false);
    };
    let mut a = a.clone();
    // one that was handed over while the service was asked
    if let Some(Kept::Account(k)) = s.kept(&app.key) {
        a.add_old(k.old);
    }
    let ends = a.ends_at;
    let blob = seal(
        &app.key,
        "signin",
        name,
        &s.url,
        &Kept::Account(Box::new(a)),
    );
    let n = c.execute(
        "UPDATE mcp_shared SET signin=?3, ends_at=?4 WHERE name=?1 AND signin_id=?2",
        params![name, id, blob, ends],
    )?;
    Ok(n == 1)
}

/// The sign-in server took the right back: stop asking and tell the admin.
fn ended(app: &AppState, name: &str, id: &str, client_too: bool) {
    let c = app.db.lock().unwrap();
    let Some(s) = read(&c, name).ok().flatten() else {
        return;
    };
    if s.signin_id.as_deref() != Some(id) {
        return;
    }
    let done = drop_signin(&c, &app.key, &s, true).and_then(|_| {
        // a registration it forgot is of no use; the admin's own client stays to be looked at
        if client_too && s.client(&app.key).is_some_and(|cl| cl.how == "registered") {
            c.execute("UPDATE mcp_shared SET client=NULL WHERE name=?1", [name])?;
        }
        Ok(())
    });
    if let Err(e) = done {
        tracing::error!(
            "the ended sign-in of the shared MCP server {name} could not be removed: {e}"
        );
        return;
    }
    say(
        &c,
        "relay",
        &format!("The sign-in of the shared server {name} ended: sign in again"),
    );
}

/// One look at every server that is on: renew what ends soon.
pub async fn tick(app: &AppState) {
    let due: Vec<String> = {
        let c = app.db.lock().unwrap();
        c.prepare(
            "SELECT name FROM mcp_shared WHERE is_on=1 AND signin IS NOT NULL AND ends_at<=?1",
        )
        .and_then(|mut st| st.query_map([now() + EARLY], |r| r.get(0))?.collect())
        .unwrap_or_else(|e| {
            tracing::warn!("shared MCP servers: cannot read whose sign-in ends: {e}");
            vec![]
        })
    };
    let one = |name: String| async move {
        if let Ok((used, Some(a))) = now_kept(app, &name) {
            // one that cannot be renewed is used until it really ends
            if a.renewal.is_some() || a.ends_at.is_some_and(|t| t <= now()) {
                let _ = renew(app, &name, used, false).await;
            }
        }
    };
    futures_util::future::join_all(due.into_iter().map(one)).await;
}

/// The background look, once a minute. Without a server it is one small question to the database.
pub fn spawn(app: AppState) {
    tokio::spawn(async move {
        loop {
            tick(&app).await;
            crate::mcpcall::sweep(&app);
            tokio::select! {
                _ = tokio::time::sleep(Duration::from_secs(60)) => {}
                _ = app.stopping() => return,
            }
        }
    });
}

// ---------- admin routes ----------

async fn no_store(mut r: axum::response::Response) -> axum::response::Response {
    r.headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    r
}

pub fn admin_router() -> Router<AppState> {
    use crate::{mcpcall, mcptools};
    const ONE: &str = "/admin/api/mcp-shared/:name";
    Router::new()
        .route("/admin/api/mcp-shared-log", get(mcpcall::admin_log))
        .route(
            &format!("{ONE}/tools"),
            get(mcptools::admin_get).put(mcptools::admin_put),
        )
        .route(&format!("{ONE}/tools/look"), post(mcptools::admin_look))
        .route("/admin/api/mcp-shared", get(admin_list))
        .route(ONE, put(admin_put).delete(admin_delete))
        .route(&format!("{ONE}/on"), put(admin_on))
        .route(&format!("{ONE}/key"), put(admin_key))
        .route(
            &format!("{ONE}/workspaces/:ws"),
            put(admin_tick).delete(admin_untick),
        )
        .route(
            &format!("{ONE}/signin"),
            post(admin_start).delete(admin_signout),
        )
        .route(&format!("{ONE}/signin/look"), post(admin_look))
        .route(
            &format!("{ONE}/signin/:id"),
            get(admin_collect).post(admin_yes).delete(admin_cancel),
        )
        .layer(axum::middleware::map_response(no_store))
}

fn answer(app: &AppState, c: &Connection) -> Res<Json<Value>> {
    Ok(Json(list(c, &app.key)?))
}

async fn admin_list(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    answer(&app, &c)
}

pub fn valid_name(n: &str) -> bool {
    (1..=64).contains(&n.len())
        && n.bytes()
            .all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'_' | b'-'))
}

/// PUT `{url, label?}`: a new server (off, no sign-in, no workspace) or a change. A new address drops the sign-in,
/// the client and every tick.
async fn admin_put(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(name): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    if !valid_name(&name) {
        return Err(invalid(
            "A name uses small letters, digits, _ and - (at most 64).",
        ));
    }
    let v = parse_body(&body)?;
    let url = check(v["url"].as_str().unwrap_or("").trim()).ok_or_else(|| {
        invalid(
            "`url` must be the server's public https address, such as https://mcp.example.com/mcp.",
        )
    })?;
    if url.query().is_some() {
        return Err(invalid(
            "`url` must have no ? part. A key goes in its own field.",
        ));
    }
    let label = match &v["label"] {
        Value::Null => name.clone(),
        l => l
            .as_str()
            .and_then(|l| store::valid_description(l).ok())
            .filter(|l| (1..=64).contains(&l.chars().count()))
            .ok_or_else(|| invalid("`label` is one line of 1 to 64 characters."))?,
    };
    let url = url.to_string();
    let (out, old, under_way) = {
        let c = app.db.lock().unwrap();
        let tx = c.unchecked_transaction()?;
        let was = read(&tx, &name)?;
        let moved = was.as_ref().is_some_and(|w| w.url != url);
        let had = ticked(&tx, &name)?;
        let mut old = None;
        match &was {
            None => {
                let taken: bool = tx.query_row(
                    "SELECT EXISTS(SELECT 1 FROM mcp WHERE name=?1)",
                    [&name],
                    |r| r.get(0),
                )?;
                let instead = v["replace"] == true;
                if taken && !instead {
                    return Err(conflict("Another shared server has this name. Remove it first or take another name."));
                }
                let n: i64 = tx.query_row("SELECT COUNT(*) FROM mcp_shared", [], |r| r.get(0))?;
                if n >= SERVERS_MAX {
                    return Err(conflict("There are 100 servers already. Remove one first."));
                }
                if taken {
                    // one step: the setup every workspace signed in to itself goes, and nobody has the new one yet
                    let lost = crate::shared::assigned_ws(&tx, "mcp", &name);
                    tx.execute("DELETE FROM mcp WHERE name=?1", [&name])?;
                    tx.execute("DELETE FROM assign WHERE kind='mcp' AND name=?1", [&name])?;
                    store::bump_and_hint(&tx, &app.key, &lost)?;
                }
                tx.execute(
                    "INSERT INTO mcp_shared(name,label,url,updated_at) VALUES(?1,?2,?3,?4)",
                    params![name, label, url, now()],
                )?;
                say(&tx, "admin", &format!("Shared server {name} added, off"));
            }
            Some(w) => {
                if moved {
                    old = drop_signin(&tx, &app.key, w, false)?;
                    tx.execute("UPDATE mcp_shared SET client=NULL WHERE name=?1", [&name])?;
                    tx.execute("DELETE FROM mcp_shared_ws WHERE name=?1", [&name])?;
                    crate::mcptools::forget(&tx, &name)?;
                }
                tx.execute(
                    "UPDATE mcp_shared SET label=?2, url=?3, updated_at=?4 WHERE name=?1",
                    params![name, label, url, now()],
                )?;
                let what = if moved {
                    "has a new address: sign in and pick the workspaces again"
                } else {
                    "changed"
                };
                say(&tx, "admin", &format!("Shared server {name} {what}"));
                store::bump_and_hint(&tx, &app.key, &had)?;
            }
        }
        tx.commit()?;
        crate::mcpcall::look_again(&app, &c);
        let under_way = if moved {
            app.mcp_shared.take(&name, None)
        } else {
            None
        };
        (answer(&app, &c)?, old, under_way)
    };
    end_taken(&app, under_way);
    let_go_kept(&app, old);
    app.notify.notify_waiters();
    Ok(out)
}

async fn admin_delete(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> Res<StatusCode> {
    auth::admin(&app, &h)?;
    let (old, under_way) = {
        let c = app.db.lock().unwrap();
        let tx = c.unchecked_transaction()?;
        let s = must(&tx, &name)?;
        let had = ticked(&tx, &name)?;
        tx.execute("DELETE FROM mcp_shared WHERE name=?1", [&name])?;
        tx.execute("DELETE FROM mcp_shared_ws WHERE name=?1", [&name])?;
        crate::mcptools::forget(&tx, &name)?;
        say(&tx, "admin", &format!("Shared server {name} removed"));
        store::bump_and_hint(&tx, &app.key, &had)?;
        tx.commit()?;
        crate::mcpcall::look_again(&app, &c);
        app.mcp_shared.lanes.lock().unwrap().remove(&name);
        (s.kept(&app.key), app.mcp_shared.take(&name, None))
    };
    end_taken(&app, under_way);
    let_go_kept(&app, old);
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

/// PUT `{on}`: a new server is off. Off is also "Stop for everyone": the sign-in and the ticks stay.
async fn admin_on(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(name): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let v = parse_body(&body)?;
    let on = v["on"]
        .as_bool()
        .ok_or_else(|| invalid("`on` is true or false."))?;
    let c = app.db.lock().unwrap();
    let tx = c.unchecked_transaction()?;
    if must(&tx, &name)?.on != on {
        tx.execute(
            "UPDATE mcp_shared SET is_on=?2, updated_at=?3 WHERE name=?1",
            params![name, on, now()],
        )?;
        let what = if on {
            "turned on"
        } else {
            "stopped for everyone"
        };
        say(&tx, "admin", &format!("Shared server {name} {what}"));
    }
    tx.commit()?;
    crate::mcpcall::look_again(&app, &c);
    answer(&app, &c)
}

async fn admin_tick(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((name, ws)): Path<(String, String)>,
) -> Res<Json<Value>> {
    set_tick(app, h, name, ws, true)
}

async fn admin_untick(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((name, ws)): Path<(String, String)>,
) -> Res<Json<Value>> {
    set_tick(app, h, name, ws, false)
}

fn set_tick(app: AppState, h: HeaderMap, name: String, ws: String, give: bool) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let out = {
        let c = app.db.lock().unwrap();
        let tx = c.unchecked_transaction()?;
        must(&tx, &name)?;
        if !store::ws_exists(&tx, &ws) {
            return Err(not_found("No such workspace."));
        }
        if give && crate::idle::unlinked(&tx, &ws) {
            return Err(conflict(
                "This workspace is not linked. Link it again first.",
            ));
        }
        let n = if give {
            tx.execute(
                "INSERT OR IGNORE INTO mcp_shared_ws(name,ws,at) VALUES(?1,?2,?3)",
                params![name, ws, now()],
            )?
        } else {
            tx.execute(
                "DELETE FROM mcp_shared_ws WHERE name=?1 AND ws=?2",
                params![name, ws],
            )?
        };
        if n > 0 {
            let who = store::ws_name(&tx, &ws).unwrap_or_else(|| ws.clone());
            let what = if give { "given to" } else { "taken away from" };
            say(&tx, "admin", &format!("Shared server {name} {what} {who}"));
            store::bump_and_hint(&tx, &app.key, std::slice::from_ref(&ws))?;
        }
        tx.commit()?;
        crate::mcpcall::look_again(&app, &c);
        answer(&app, &c)?
    };
    app.notify.notify_waiters();
    Ok(out)
}

/// Put a sign-in in the place of whatever was there, for exactly the address it was made for.
fn keep(
    app: &AppState,
    c: &Connection,
    name: &str,
    url: &str,
    kept: &Kept,
    client: Option<&Client>,
) -> Res<Option<Kept>> {
    let tx = c.unchecked_transaction()?;
    let s = must(&tx, name)?;
    if s.url != url {
        return Err(conflict(
            "The server's address changed meanwhile. Sign in again.",
        ));
    }
    let (ends, what) = match kept {
        Kept::Key { .. } => (None, "has a fixed key"),
        Kept::Account(a) => (a.ends_at, "is signed in"),
    };
    let blob = seal(&app.key, "signin", name, url, kept);
    tx.execute(
        "UPDATE mcp_shared SET signin=?2, signin_id=?3, ends_at=?4, ended_at=NULL, updated_at=?5 WHERE name=?1",
        params![name, blob, rand_token("", 16), ends, now()],
    )?;
    if let Some(cl) = client {
        let blob = seal(&app.key, "client", name, url, cl);
        tx.execute(
            "UPDATE mcp_shared SET client=?2 WHERE name=?1",
            params![name, blob],
        )?;
    }
    say(&tx, "admin", &format!("Shared server {name} {what}"));
    tx.commit()?;
    crate::mcpcall::look_again(app, c);
    Ok(s.kept(&app.key))
}

/// PUT `{key, header?}`: a service with a fixed key. Without `header` it goes as `Authorization: Bearer`.
async fn admin_key(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(name): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let v = parse_body(&body)?;
    let key = v["key"].as_str().unwrap_or("").trim();
    if !(KEY_MIN..=KEY_MAX).contains(&key.len()) || !mauth::secret_ok(key) {
        return Err(invalid(
            "`key` is the key alone, one word of 16 to 4096 letters, digits and symbols.",
        ));
    }
    let header = match &v["header"] {
        Value::Null => "authorization".to_string(),
        n => n.as_str().unwrap_or("").to_ascii_lowercase(),
    };
    let odd = header.is_empty()
        || header.len() > 64
        || !header
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-')
        || [
            "content-",
            "mcp-",
            "x-orch-",
            "x-forwarded-",
            "proxy-",
            "sec-",
        ]
        .iter()
        .any(|p| header.starts_with(p));
    if odd || TAKEN.contains(&header.as_str()) {
        return Err(invalid(
            "`header` is the name the service gives for its key, such as X-Api-Key.",
        ));
    }
    let kept = Kept::Key {
        header,
        key: key.into(),
    };
    let (out, old, under_way) = {
        let c = app.db.lock().unwrap();
        let url = must(&c, &name)?.url;
        let old = keep(&app, &c, &name, &url, &kept, None)?;
        (answer(&app, &c)?, old, app.mcp_shared.take(&name, None))
    };
    end_taken(&app, under_way);
    let_go_kept(&app, old);
    Ok(out)
}

fn back_of(app: &AppState, issuer: &str) -> Res<(String, String)> {
    let part = mauth::part_of(issuer);
    crate::mcpclient::addresses(&app.cfg.public_url, TEAM, &part).ok_or_else(|| {
        conflict("This relay has no public https address, so nobody can sign in through it.")
    })
}

fn failed(f: Fail) -> ApiError {
    conflict(f.words())
}

/// POST: where this server signs in, before anything is started: `{issuer, return_address, client}`, client =
/// `own` (kept), `by_itself` or `needed` (the admin makes one at the service, with that return address).
async fn admin_look(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let s = must(&app.db.lock().unwrap(), &name)?;
    let p = mauth::discover(&*app.mcp_shared.web(), &s.url)
        .await
        .map_err(failed)?;
    let (_, back) = back_of(&app, &p.issuer)?;
    let own = s
        .client(&app.key)
        .is_some_and(|c| c.how == "own" && c.issuer == p.issuer && c.back == back);
    let client = match own {
        true => "own",
        false if p.reads_description || p.register.is_some() => "by_itself",
        false => "needed",
    };
    Ok(Json(
        json!({"issuer": p.issuer, "page": p.page.host_str(), "return_address": back, "client": client}),
    ))
}

/// The client the admin made at the service: only for the sign-in server they saw (`issuer`), so a server that
/// names another one later never gets its secret.
fn own_client(v: &Value, p: &Place, back: &str) -> Res<Option<Client>> {
    if v.is_null() {
        return Ok(None);
    }
    let text = |k: &str| v[k].as_str().map(str::trim).filter(|s| !s.is_empty());
    if text("issuer").map(|i| i.trim_end_matches('/')) != Some(p.issuer.as_str()) {
        return Err(conflict("This client is for another sign-in server than the one the server names now. Look again."));
    }
    let id = text("id").filter(|s| s.len() <= 512 && mauth::secret_ok(s));
    let secret = text("secret");
    if id.is_none() || secret.is_some_and(|s| s.len() > 512 || !mauth::keepable(s)) {
        return Err(invalid(
            "`client` is {issuer, id, secret}: the client ID and secret as the service shows them.",
        ));
    }
    Ok(Some(Client {
        issuer: p.issuer.clone(),
        id: id.unwrap_or_default().into(),
        secret: secret.map(str::to_string),
        back: back.into(),
        how: "own".into(),
        ends: None,
    }))
}

/// POST `{client?: {issuer, id, secret?}, another?}`: begin a sign-in. `{id, url, issuer, expires_in}`: the portal
/// opens `url` in a new tab and asks for the outcome with `id`, which nobody else gets.
async fn admin_start(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(name): Path<String>,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    auth::admin(&app, &h)?;
    let v = if body.is_empty() {
        json!({})
    } else {
        parse_body(&body)?
    };
    let s = must(&app.db.lock().unwrap(), &name)?;
    let web = app.mcp_shared.web();
    let p = mauth::discover(&*web, &s.url).await.map_err(failed)?;
    let (described, back) = back_of(&app, &p.issuer)?;
    let still = |c: &Client| {
        c.issuer == p.issuer
            && c.back == back
            && c.ends.is_none_or(|t| t > now() + WAIT.as_secs() as i64)
    };
    let kept = s.client(&app.key).filter(still);
    // pressed twice: the registration just made is used again
    let waiting = {
        let open = app.mcp_shared.open.lock().unwrap();
        open.get(&name).map(|p| p.client.clone()).filter(still)
    };
    // the admin's own client first, then the relay's description, then open registration (plan S3)
    let client = if let Some(c) = own_client(&v["client"], &p, &back)? {
        c
    } else if let Some(c) = kept.clone().filter(|c| c.how == "own") {
        c
    } else if p.reads_description {
        Client {
            issuer: p.issuer.clone(),
            id: described,
            secret: None,
            back,
            how: "described".into(),
            ends: None,
        }
    } else if let Some(c) = kept
        .or(waiting)
        .filter(|c| c.how == "registered" && p.register.is_some())
    {
        c
    } else if let Some(at) = &p.register {
        mauth::register(&*web, at, &p.issuer, &back)
            .await
            .map_err(failed)?
    } else {
        return Err(conflict(format!(
            "This service needs a client of your own. Make one there with the return address {back}, then enter its ID and secret here."
        )));
    };
    let (state, verifier, id) = (rand_token("", 32), rand_token("", 48), rand_token("", 32));
    let url = mauth::page_url(&p, &client, &state, &verifier, v["another"] == true);
    end_pending(&app, &name, None);
    app.mcp_returns.register(
        TEAM,
        &mauth::part_of(&p.issuer),
        &sha256_hex(state.as_bytes()),
        WAIT,
    )?;
    let out = json!({"id": id, "url": url, "issuer": p.issuer, "expires_in": WAIT.as_secs()});
    let pending = Pending {
        id: id.clone(),
        url: s.url,
        state,
        verifier,
        place: p,
        client,
        until: Instant::now() + WAIT,
        step: Step::Out,
    };
    let before = app
        .mcp_shared
        .open
        .lock()
        .unwrap()
        .insert(name.clone(), pending);
    if let Some(b) = before {
        // two starts at the same moment: the later one counts
        app.mcp_returns
            .drop_one(TEAM, &sha256_hex(b.state.as_bytes()));
    }
    // one nobody finishes leaves the memory on time, and is cancelled when an account was there already
    let a = app.clone();
    tokio::spawn(async move {
        tokio::time::sleep(WAIT).await;
        end_pending(&a, &name, Some(&id));
    });
    Ok((StatusCode::CREATED, Json(out)))
}

fn no_such_signin() -> ApiError {
    not_found("No such sign-in is waiting. Start again.")
}

/// GET `?wait=0..25`: `{state: waiting | account | failed, account?, message?}`. The answer of the return page is
/// fetched here, by the tab that started the sign-in.
async fn admin_collect(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((name, id)): Path<(String, String)>,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let wait = q.get("wait").and_then(|w| w.parse::<u64>().ok());
    let deadline = Instant::now() + Duration::from_secs(wait.unwrap_or(0).min(25));
    loop {
        let (came, moved) = (app.mcp_returns.arrived(), app.mcp_shared.moved.notified());
        tokio::pin!(came, moved);
        came.as_mut().enable();
        moved.as_mut().enable();
        let mut query = None;
        let said = app
            .mcp_shared
            .with(&name, &id, |p| match &p.step {
                Step::Out => {
                    let hash = sha256_hex(p.state.as_bytes());
                    query = app.mcp_returns.fetch(TEAM, &hash).flatten();
                    if query.is_some() {
                        app.mcp_returns.drop_one(TEAM, &hash);
                        p.step = Step::Busy; // only once, however many ask
                    }
                    None
                }
                Step::Busy => None,
                Step::Ask(t) => Some(json!({"state": "account", "account": t.account})),
                Step::Failed(m) => Some(json!({"state": "failed", "message": m})),
            })
            .ok_or_else(no_such_signin)?;
        if let Some(out) = said {
            if out["state"] == "failed" {
                app.mcp_shared.take(&name, Some(&id));
            }
            return Ok(Json(out));
        }
        if let Some(query) = query {
            // on its own task: a tab that closes now does not leave an account half signed in
            tokio::spawn(finish(app.clone(), name.clone(), id.clone(), query));
        }
        if Instant::now() >= deadline {
            return Ok(Json(json!({"state": "waiting"})));
        }
        tokio::select! {
            _ = &mut came => {}
            _ = &mut moved => {}
            _ = tokio::time::sleep_until(deadline.into()) => {}
            _ = app.stopping() => return Ok(Json(json!({"state": "waiting"}))),
        }
    }
}

/// Check the answer and exchange its code; the account then waits for the admin's yes.
async fn finish(app: AppState, name: String, id: String, query: String) {
    let live = &app.mcp_shared;
    let Some((place, client, state, verifier)) = live.with(&name, &id, |p| {
        (
            p.place.clone(),
            p.client.clone(),
            p.state.clone(),
            p.verifier.clone(),
        )
    }) else {
        return;
    };
    let with = mauth::renewal_of(&place, &client);
    let got = match mauth::code_of(&place, &state, &query) {
        Ok(code) => mauth::exchange(&*live.web(), &place, &with, &code, &verifier).await,
        Err(f) => Err(f),
    };
    let mut got = Some(got);
    live.with(&name, &id, |p| {
        p.step = match got.take() {
            Some(Ok(t)) => Step::Ask(t),
            Some(Err(f)) => Step::Failed(f.words()),
            None => Step::Busy,
        }
    });
    live.moved.notify_waiters();
    // cancelled or replaced meanwhile: nobody can say yes to this account any more
    if let Some(Ok(t)) = got {
        let_go(&app, Account::new(t, with));
    }
}

/// POST: "Use this account for the team". Only now the sign-in is kept.
async fn admin_yes(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((name, id)): Path<(String, String)>,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let ready = app
        .mcp_shared
        .with(&name, &id, |p| matches!(p.step, Step::Ask(_)))
        .ok_or_else(no_such_signin)?;
    if !ready {
        return Err(conflict("This sign-in is not finished yet."));
    }
    let (out, unused) = {
        let c = app.db.lock().unwrap();
        let p = app
            .mcp_shared
            .take(&name, Some(&id))
            .ok_or_else(no_such_signin)?;
        let with = mauth::renewal_of(&p.place, &p.client);
        let Step::Ask(t) = p.step else {
            return Err(no_such_signin());
        };
        let kept = Kept::Account(Box::new(Account::new(t, with)));
        match keep(&app, &c, &name, &p.url, &kept, Some(&p.client)) {
            Ok(old) => (answer(&app, &c), old),
            Err(e) => (Err(e), Some(kept)),
        }
    };
    let_go_kept(&app, unused);
    out
}

async fn admin_cancel(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((name, id)): Path<(String, String)>,
) -> Res<StatusCode> {
    auth::admin(&app, &h)?;
    if end_pending(&app, &name, Some(&id)) {
        Ok(StatusCode::NO_CONTENT)
    } else {
        Err(no_such_signin())
    }
}

/// DELETE: Sign out. Gone here at once, then the service is asked to cancel it: `{cancelled}`; false = remove the
/// access in the account itself.
async fn admin_signout(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let (old, under_way) = {
        let c = app.db.lock().unwrap();
        let tx = c.unchecked_transaction()?;
        let s = must(&tx, &name)?;
        let old = drop_signin(&tx, &app.key, &s, false)?;
        if s.signin.is_some() {
            say(&tx, "admin", &format!("Shared server {name} signed out"));
        }
        tx.commit()?;
        crate::mcpcall::look_again(&app, &c);
        (old, app.mcp_shared.take(&name, None))
    };
    end_taken(&app, under_way);
    let Some(Kept::Account(a)) = old else {
        return Ok(Json(json!({"cancelled": false})));
    };
    let web = app.mcp_shared.web();
    let (web2, a2) = (web.clone(), a.clone());
    // on tasks of their own: a page that closes does not stop them, and nobody waits for the earlier ones
    tokio::spawn(async move { take_back_old(&*web2, &a2).await });
    let job = tokio::spawn(async move {
        mauth::take_back(&*web, &a.with, &a.access, a.renewal.as_deref()).await
    });
    Ok(Json(json!({"cancelled": job.await.unwrap_or(false)})))
}
