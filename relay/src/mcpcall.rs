//! Calls to shared MCP servers through the relay (ORCH-5191, contracts/mcp-shared.md sections 2 to 9):
//! `/v1/mcp/shared/<server>`. The relay answers everything itself but `tools/call`; that one it writes anew, sends once
//! with the team sign-in, and reads the answer into a new one.
//!
//! - Nothing passes without a tick for the workspace and one for the tool. Both are read on every call, again right
//!   before the first byte goes out and again before the answer goes back.
//! - Every change of what is allowed calls `look_again` while it still holds the database: calls and sessions that are
//!   no longer allowed end at that moment.
//! - `Latch` (mcpwire.rs) knows whether a call left. "Not done" is only said when it surely did not.
//! - No argument, answer, sign-in, session id or address in the log or in an error.
use crate::auth;
use crate::crypto::Key;
use crate::error::*;
use crate::mcpshared::{self as shared, Access, After401, Why};
use crate::mcptools::{self as tools, Tool};
use crate::mcpwire::{self as wire, Broke, Latch, Opened, Peer, Reader};
use crate::state::AppState;
use crate::util::*;
use axum::body::{Body, Bytes};
use axum::extract::{Query, Request, State};
use axum::http::{header, HeaderMap, HeaderValue, Method, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use futures_util::{Stream, StreamExt};
use hmac::{Hmac, Mac};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::pin::Pin;
use std::sync::atomic::{AtomicBool, Ordering::SeqCst};
use std::sync::{Arc, Mutex};
use std::task::{Context, Poll};
use std::time::{Duration, Instant};
use tokio::sync::{oneshot, watch};

pub const PATH: &str = "/v1/mcp/shared/";
const KEY: &str = "io.severin.orch/mcp-shared";
const META: &str = "io.modelcontextprotocol/";
const PARAMS_MAX: usize = 8 * 1024;
/// A message's id comes back in its answer, which may wait long for a helper that does not read.
const ID_MAX: usize = 256;
const TEXT_MAX: usize = 2000;
const LOG_SECS: i64 = 90 * 86_400;
const PIECE: usize = 64 * 1024;
/// What the relay sends on the side (a cancel, the end of a session) may take this long.
const ASIDE: Duration = Duration::from_secs(5);
const OPEN: Duration = Duration::from_secs(30);
const PINGS_MAX: usize = 20;
/// The headers of contract 2.1, each at most once.
const ONCE: [&str; 10] = [
    "authorization",
    "x-orch-workspace",
    "x-orch-version",
    "content-type",
    "content-length",
    "accept",
    "mcp-protocol-version",
    "mcp-method",
    "mcp-name",
    "mcp-session-id",
];

/// Contract section 6; fields so tests can lower them.
#[derive(Clone)]
pub struct Limits {
    pub call: Duration,
    pub alive: Duration,
    pub body: Duration,
    pub hand_over: Duration,
    pub session: Duration,
    pub sessions: usize,
    pub here: usize,
    pub everywhere: usize,
    pub calls: u32,
    pub messages: u32,
}

impl Default for Limits {
    fn default() -> Limits {
        Limits {
            call: Duration::from_secs(300),
            alive: Duration::from_secs(15),
            body: Duration::from_secs(30),
            hand_over: Duration::from_secs(60),
            session: Duration::from_secs(3600),
            sessions: 32,
            here: 4,
            everywhere: 16,
            calls: 60,
            messages: 300,
        }
    }
}

/// Calls and sessions under way, only in memory. Lock order: the database first, then one of these.
#[derive(Default)]
pub struct Live {
    pub limits: Mutex<Limits>,
    running: Mutex<HashMap<String, Running>>,
    sessions: Mutex<HashMap<String, Arc<Session>>>,
    /// workspace -> its calls that hold a place
    places: Arc<Mutex<HashMap<String, usize>>>,
    /// workspace -> (messages, tool calls) of the minute
    rates: Mutex<HashMap<String, [(i64, u32); 2]>>,
}

impl Live {
    fn limits(&self) -> Limits {
        self.limits.lock().unwrap().clone()
    }

    /// Count one of the minute; false = over the limit.
    fn count(&self, ws: &str, which: usize, most: u32) -> bool {
        let mut m = self.rates.lock().unwrap();
        let r = &mut m.entry(ws.into()).or_default()[which];
        if now() - r.0 >= 60 || r.0 > now() {
            *r = (now(), 0);
        }
        r.1 = r.1.saturating_add(1);
        r.1 <= most
    }

    fn place(&self, ws: &str, l: &Limits) -> Option<Place> {
        let mut m = self.places.lock().unwrap();
        if m.values().sum::<usize>() >= l.everywhere || m.get(ws).is_some_and(|n| *n >= l.here) {
            return None;
        }
        *m.entry(ws.into()).or_default() += 1;
        Some(Place {
            of: self.places.clone(),
            ws: ws.into(),
        })
    }

    /// Tests only: as if every session had been unused for so much longer.
    pub fn pass_time(&self, by: Duration) {
        for s in self.sessions.lock().unwrap().values() {
            let mut used = s.used.lock().unwrap();
            *used = used.checked_sub(by).unwrap_or(*used);
        }
    }

    fn cut(&self, which: impl Fn(&Running) -> bool) {
        let m = self.running.lock().unwrap();
        for r in m.values().filter(|r| which(r)) {
            r.cut.send_replace(true);
        }
    }
}

/// One of the calls at once, held until its answer is handed over.
struct Place {
    of: Arc<Mutex<HashMap<String, usize>>>,
    ws: String,
}

impl Drop for Place {
    fn drop(&mut self) {
        let mut m = self.of.lock().unwrap();
        if let Some(n) = m.get_mut(&self.ws) {
            *n -= 1;
            if *n == 0 {
                m.remove(&self.ws);
            }
        }
    }
}

/// What a call was let in with.
#[derive(Clone)]
struct Grant {
    ws: String,
    server: String,
    url: String,
    signin_id: Option<String>,
    tool: String,
}

struct Running {
    grant: Grant,
    /// the helper's own id and session, for its `notifications/cancelled`
    rid: Value,
    session: Option<String>,
    cut: watch::Sender<bool>,
}

struct Session {
    ws: String,
    server: String,
    url: String,
    signin_id: Option<String>,
    /// it began while the server was stopped, so that stop does not end it; the next one does
    while_off: AtomicBool,
    used: Mutex<Instant>,
    over: AtomicBool,
    /// the real server's session, opened by the first tool call
    up: tokio::sync::Mutex<Option<(Access, Opened)>>,
}

// ---------- the words (contract 5.2) ----------

#[derive(Clone, Debug, PartialEq)]
enum Code {
    NotShared,
    ToolOff,
    Stopped,
    SigninNeeded,
    SigninRenewed,
    RateLimited,
    Busy,
    CallTooBig,
    NotLogged,
    Unreachable,
    AccountRefused,
    AsksPerson,
    ServerError(String),
    AnswerTooBig,
    MaybeDone,
}

impl Code {
    /// (code, what the log says, the words)
    fn row(&self) -> (&'static str, &'static str, &'static str) {
        match self {
            Code::NotShared => (
                "not_shared",
                "refused",
                "{server} is not shared with this workspace. Go on without it.",
            ),
            Code::ToolOff => (
                "tool_off",
                "refused",
                "The relay admin has not allowed this tool of {server}. Use another one or go on without it.",
            ),
            Code::Stopped => (
                "stopped",
                "refused",
                "The relay admin stopped {server} for everyone. Go on without it.",
            ),
            Code::SigninNeeded => (
                "signin_needed",
                "refused",
                "The relay admin must sign in to {server} again. Go on without it.",
            ),
            Code::SigninRenewed => (
                "signin_renewed",
                "unknown",
                "{server} did not accept this call, and its sign-in was renewed just now. Check that nothing happened, then call the tool again.",
            ),
            Code::RateLimited => (
                "rate_limited",
                "refused",
                "This workspace made too many calls in a minute. Wait a minute, then call the tool again.",
            ),
            Code::Busy => (
                "busy",
                "refused",
                "Too many calls to shared tools are running. Wait a moment, then call the tool again.",
            ),
            Code::CallTooBig => (
                "call_too_big",
                "refused",
                "This call is too big for the relay. Send less.",
            ),
            Code::NotLogged => (
                "not_logged",
                "refused",
                "The relay could not write down this call, so it did not make it. Try again later.",
            ),
            Code::Unreachable => (
                "unreachable",
                "refused",
                "The relay can't reach {server} right now. Try again later.",
            ),
            Code::AccountRefused => (
                "account_refused",
                "error",
                "{server} refused this: the team account may not do it. Do not try again.",
            ),
            Code::AsksPerson => (
                "asks_person",
                "unknown",
                "{server} asks something only a person can answer, and that does not pass through the relay. Do not repeat this call; go on without it.",
            ),
            Code::ServerError(_) => (
                "server_error",
                "error",
                "{server} answered with an error: ",
            ),
            Code::AnswerTooBig => (
                "answer_too_big",
                "unknown",
                "The answer of {server} is too big for the relay. It may already have happened; check before you repeat it, and ask for less.",
            ),
            Code::MaybeDone => (
                "maybe_done",
                "unknown",
                "The call to {server} was cut before its answer arrived. It may already have happened; check before you repeat it.",
            ),
        }
    }

    fn words(&self, server: &str) -> String {
        let mut t = self.row().2.replace("{server}", server);
        if let Code::ServerError(text) = self {
            t.push_str(text);
        }
        t
    }
}

fn code_of(w: Why) -> Code {
    match w {
        Why::NotThere => Code::NotShared,
        Why::Stopped => Code::Stopped,
        Why::SigninNeeded => Code::SigninNeeded,
        Why::Unreachable => Code::Unreachable,
    }
}

// ---------- what is allowed now ----------

/// Why a call let in with `g` may not go on, or `None`. `sent`: it is at the server already; then a sign-in that ended
/// by itself does not cut it, but one the admin took back does.
fn standing(c: &Connection, g: &Grant, sent: bool) -> Option<Code> {
    let row = c
        .query_row(
            "SELECT url,is_on,signin_id,ended_at,
               EXISTS(SELECT 1 FROM mcp_shared_ws w WHERE w.name=s.name AND w.ws=?2),
               EXISTS(SELECT 1 FROM mcp_shared_tools t WHERE t.name=s.name AND t.tool=?3)
             FROM mcp_shared s WHERE name=?1",
            params![g.server, g.ws, g.tool],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, bool>(1)?,
                    r.get::<_, Option<String>>(2)?,
                    r.get::<_, Option<i64>>(3)?,
                    r.get::<_, bool>(4)?,
                    r.get::<_, bool>(5)?,
                ))
            },
        )
        .optional();
    let row = match row {
        Ok(r) => r,
        Err(e) => {
            tracing::error!("shared MCP servers: cannot read what is allowed: {e}");
            return Some(Code::Unreachable);
        }
    };
    let Some((url, on, signin, ended, ticked, tool)) = row else {
        return Some(Code::NotShared);
    };
    if !ticked || url != g.url {
        return Some(Code::NotShared);
    }
    if !tool {
        return Some(Code::ToolOff);
    }
    if !on {
        return Some(Code::Stopped);
    }
    match signin {
        None if sent && ended.is_some() => None,
        None => Some(Code::SigninNeeded),
        // another account: this call was let in for the one before
        s if s != g.signin_id => Some(Code::Unreachable),
        _ => None,
    }
}

/// Whether a session still counts (contract 3.4).
fn session_stands(c: &Connection, s: &Session) -> bool {
    let row = c.query_row(
        "SELECT url,is_on,signin_id,ended_at,
           EXISTS(SELECT 1 FROM mcp_shared_ws w WHERE w.name=s.name AND w.ws=?2)
         FROM mcp_shared s WHERE name=?1",
        [&s.server, &s.ws],
        |r| {
            let signin: Option<String> = r.get(2)?;
            let ended = r.get::<_, Option<i64>>(3)?.is_some();
            let same = signin == s.signin_id || (signin.is_none() && ended);
            let on: bool = r.get(1)?;
            if on {
                s.while_off.store(false, SeqCst);
            }
            let on = on || s.while_off.load(SeqCst);
            Ok(r.get::<_, String>(0)? == s.url && on && same && r.get::<_, bool>(4)?)
        },
    );
    row.unwrap_or(false)
}

/// Something about shared servers changed: end every call and session that is no longer allowed. Called with the
/// database still held, after the commit, so nothing is let in or allowed again in between.
pub fn look_again(app: &AppState, c: &Connection) {
    let calls = &app.mcp_shared.calls;
    calls.cut(|r| standing(c, &r.grant, true).is_some());
    let gone: Vec<String> = {
        let m = calls.sessions.lock().unwrap();
        let gone = m.iter().filter(|(_, s)| !session_stands(c, s));
        gone.map(|(id, _)| id.clone()).collect()
    };
    for id in gone {
        end_session(app, &id, true);
    }
}

/// End a session here: its calls are cut, and the real server is told, so none pile up on the team account.
fn end_session(app: &AppState, id: &str, tell: bool) -> bool {
    let calls = &app.mcp_shared.calls;
    let Some(s) = calls.sessions.lock().unwrap().remove(id) else {
        return false;
    };
    s.over.store(true, SeqCst);
    calls.cut(|r| r.session.as_deref() == Some(id));
    if !tell {
        return true;
    }
    let app = app.clone();
    tokio::spawn(async move {
        // one that is just being opened is waited for
        let Some((mut access, o)) = s.up.lock().await.take() else {
            return;
        };
        let Some(up) = o.session else { return };
        // renewed meanwhile: the newer sign-in; signed out: the one the session had, before it goes out of memory
        if let Ok(a) = shared::access_even_off(&app, &s.server).await {
            if a.signin_id == access.signin_id {
                access = a;
            }
        }
        let end = async {
            if let Ok(p) = Peer::dial(&app, &s.url, access).await {
                let _ = p
                    .send(&wire::older_headers(&o.version, Some(&up)), None)
                    .await;
            }
        };
        let _ = tokio::time::timeout(ASIDE, end).await;
    });
    true
}

/// Sessions nobody used for an hour, once a minute.
pub fn sweep(app: &AppState) {
    let calls = &app.mcp_shared.calls;
    let most = calls.limits().session;
    let idle: Vec<String> = {
        let m = calls.sessions.lock().unwrap();
        let idle = m
            .iter()
            .filter(|(_, s)| s.used.lock().unwrap().elapsed() > most);
        idle.map(|(id, _)| id.clone()).collect()
    };
    for id in idle {
        end_session(app, &id, true);
    }
    let old = now() - 60;
    let mut rates = calls.rates.lock().unwrap();
    rates.retain(|_, r| r.iter().any(|w| w.0 > old));
}

// ---------- the log (contract section 7) ----------

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS mcp_shared_log(seq INTEGER PRIMARY KEY AUTOINCREMENT, call TEXT,
            at INTEGER NOT NULL, ws TEXT NOT NULL, server TEXT NOT NULL, tool TEXT, result TEXT NOT NULL, code TEXT,
            ms INTEGER, sent INTEGER NOT NULL, received INTEGER, args TEXT, count INTEGER NOT NULL DEFAULT 1);
        CREATE INDEX IF NOT EXISTS mcp_shared_log_at ON mcp_shared_log(at);
        CREATE INDEX IF NOT EXISTS mcp_shared_log_over ON mcp_shared_log(ws, at) WHERE code='rate_limited';",
    )
}

/// At the start nothing runs: a call the relay went down with may have happened.
pub fn after_start(c: &Connection) -> rusqlite::Result<usize> {
    c.execute(
        "UPDATE mcp_shared_log SET result='unknown', code='maybe_done' WHERE result='started'",
        [],
    )
}

/// One piece of the hourly purge.
pub fn purge(c: &Connection, at: i64, most: usize) -> rusqlite::Result<usize> {
    c.execute(
        "DELETE FROM mcp_shared_log WHERE seq IN (SELECT seq FROM mcp_shared_log WHERE at<?1 LIMIT ?2)",
        params![at - LOG_SECS, most as i64],
    )
}

struct Line<'a> {
    call: &'a str,
    ws: &'a str,
    server: &'a str,
    tool: &'a str,
    sent: usize,
    args: &'a str,
}

const NO_SERVER: &str = "(not shared)";
const NO_TOOL: &str = "(not allowed)";

fn write(
    c: &Connection,
    l: &Line,
    result: &str,
    code: Option<&str>,
    ms: Option<i64>,
) -> rusqlite::Result<i64> {
    c.execute(
        "INSERT INTO mcp_shared_log(call,at,ws,server,tool,result,code,ms,sent,args) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10)",
        params![l.call, now(), l.ws, l.server, l.tool, result, code, ms, l.sent as i64, l.args],
    )?;
    Ok(c.last_insert_rowid())
}

/// Calls over the limit share one line per workspace, server and minute, so nobody can fill the log.
fn write_over(c: &Connection, ws: &str, server: &str, sent: usize) -> rusqlite::Result<()> {
    let minute = now().div_euclid(60) * 60;
    let n = c.execute(
        "UPDATE mcp_shared_log SET count=count+1 WHERE code='rate_limited' AND ws=?1 AND server=?2 AND at>=?3",
        params![ws, server, minute],
    )?;
    if n == 0 {
        c.execute(
            "INSERT INTO mcp_shared_log(at,ws,server,result,code,sent) VALUES(?1,?2,?3,'refused','rate_limited',?4)",
            params![now(), ws, server, sent as i64],
        )?;
    }
    Ok(())
}

fn mac(key: &[u8], of: &[u8]) -> Vec<u8> {
    let mut m = Hmac::<sha2::Sha256>::new_from_slice(key).expect("any length");
    m.update(of);
    m.finalize().into_bytes().to_vec()
}

/// Shows repeated calls of one workspace and nothing more (contract section 7).
pub fn args_hash(key: &[u8], ws: &str, server: &str, tool: &str, args: &Value) -> String {
    let all = json!([ws, server, tool, args]).to_string();
    hex::encode(mac(key, all.as_bytes()))[..16].into()
}

fn args_key(key: &Key) -> Vec<u8> {
    mac(key, b"mcp-shared-log-args")
}

/// GET `?server=&workspace=&before=&limit=`: `{items: [line…], next}`, the newest first. `next` goes into `before`.
pub async fn admin_log(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let num = |k: &str, d: i64| match q.get(k) {
        None => Ok(d),
        Some(v) => v
            .parse::<i64>()
            .map_err(|_| invalid(format!("`{k}` is a whole number."))),
    };
    let (before, limit) = (num("before", i64::MAX)?, num("limit", 100)?.clamp(1, 500));
    let c = app.db.lock().unwrap();
    let rows: Vec<(i64, Value)> = c
        .prepare(
            "SELECT seq,call,at,ws,server,tool,result,code,ms,sent,received,args,count FROM mcp_shared_log
             WHERE seq<?1 AND (?2 IS NULL OR server=?2) AND (?3 IS NULL OR ws=?3) ORDER BY seq DESC LIMIT ?4",
        )?
        .query_map(params![before, q.get("server"), q.get("workspace"), limit], |r| {
            let text = |i: usize| r.get::<_, Option<String>>(i);
            let int = |i: usize| r.get::<_, Option<i64>>(i);
            Ok((
                r.get(0)?,
                json!({"call": text(1)?, "at": fmt_time(r.get(2)?), "workspace": text(3)?, "server": text(4)?,
                    "tool": text(5)?, "result": text(6)?, "code": text(7)?, "ms": int(8)?, "sent": int(9)?,
                    "received": int(10)?, "args": text(11)?, "count": int(12)?}),
            ))
        })?
        .collect::<Result<_, _>>()?;
    let next = (rows.len() as i64 == limit).then(|| rows.last().map(|r| r.0));
    let items: Vec<Value> = rows.into_iter().map(|r| r.1).collect();
    Ok(Json(json!({"items": items, "next": next.flatten()})))
}

// ---------- the route ----------

fn plain(status: StatusCode, code: &'static str, message: &str) -> ApiError {
    ApiError {
        status,
        code,
        message: message.into(),
    }
}

fn unreadable() -> ApiError {
    plain(
        StatusCode::BAD_REQUEST,
        "invalid",
        "Send one JSON-RPC message with a method and an id that is a text or a whole number.",
    )
}

/// `/v1/mcp/shared/<server>`, every method.
pub async fn route(State(app): State<AppState>, req: Request) -> Response {
    let mut r = match serve(&app, req, Instant::now()).await {
        Ok(r) => r,
        Err(e) => e.into_response(),
    };
    r.headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    r
}

async fn serve(app: &AppState, req: Request, arrived: Instant) -> Res<Response> {
    let (parts, body) = req.into_parts();
    let h = &parts.headers;
    // as it was sent: nothing is decoded, so no spelling leads to another place
    let server = parts.uri.path().strip_prefix(PATH);
    let server = server
        .filter(|s| shared::valid_name(s))
        .ok_or_else(|| not_found("No such route."))?;
    if parts.method != Method::POST && parts.method != Method::DELETE {
        let e = plain(
            StatusCode::METHOD_NOT_ALLOWED,
            "not_allowed",
            "Only POST and DELETE work here.",
        );
        return Ok((
            [(header::ALLOW, HeaderValue::from_static("POST, DELETE"))],
            e,
        )
            .into_response());
    }
    let ws = auth::workspace(&app.db.lock().unwrap(), h)?;
    if h.contains_key(header::ORIGIN) {
        return Err(forbidden("A browser cannot use this address."));
    }
    let calls = &app.mcp_shared.calls;
    let l = calls.limits();
    if !calls.count(&ws, 0, l.messages) {
        return Err(limited("Too many messages in a minute. Wait a minute."));
    }
    let twice = |k: &str| h.get_all(k).iter().count() > 1;
    let params_twice = || {
        let mut names = h.keys().map(|k| k.as_str());
        names.any(|k| k.starts_with("mcp-param-") && twice(k))
    };
    if ONCE.iter().any(|k| twice(k)) || params_twice() {
        return Err(plain(
            StatusCode::BAD_REQUEST,
            "invalid",
            "A header came twice.",
        ));
    }
    if parts.method == Method::DELETE {
        let id = head(h, "mcp-session-id").unwrap_or_default();
        find_session(app, id, &ws, server).ok_or_else(over)?;
        end_session(app, id, true);
        return Ok(StatusCode::NO_CONTENT.into_response());
    }
    let len = head(h, "content-length").and_then(|v| v.parse::<usize>().ok());
    let len = len.ok_or_else(|| {
        plain(
            StatusCode::LENGTH_REQUIRED,
            "length_required",
            "Send the message with its length (Content-Length).",
        )
    })?;
    if len > wire::CALL_MAX {
        return Err(too_large("A message may have 1 MB at most."));
    }
    let raw = tokio::time::timeout(l.body, axum::body::to_bytes(body, wire::CALL_MAX));
    let Ok(raw) = raw.await else {
        let e = plain(
            StatusCode::REQUEST_TIMEOUT,
            "too_slow",
            "The message took too long to arrive.",
        );
        let close = [(header::CONNECTION, HeaderValue::from_static("close"))];
        return Ok((close, e).into_response());
    };
    let m = Msg::read(&raw.map_err(|_| unreadable())?)?;
    let next = {
        let c = app.db.lock().unwrap();
        // the body may take its time: a key replaced or stopped meanwhile lets nothing in
        if auth::workspace(&c, h)? != ws {
            return Err(plain(
                StatusCode::UNAUTHORIZED,
                "unauthorized",
                "The key of this workspace changed.",
            ));
        }
        decide(app, &c, &l, &ws, server, h, m, arrived)?
    };
    Ok(match next {
        Next::Say(r) => *r,
        Next::Wait(w) => {
            let streams = head(h, "accept").is_some_and(|a| {
                a.split(',').any(|a| {
                    let kind = a.split(';').next().unwrap_or("").trim();
                    kind.eq_ignore_ascii_case("text/event-stream")
                })
            });
            wait(w, &l, arrived, streams).await
        }
    })
}

fn head<'a>(h: &'a HeaderMap, k: &str) -> Option<&'a str> {
    h.get(k)?.to_str().ok()
}

fn over() -> ApiError {
    not_found("This session is over. Connect again.")
}

/// A session of exactly this workspace and server; every other one is unknown.
fn find_session(app: &AppState, id: &str, ws: &str, server: &str) -> Option<Arc<Session>> {
    let calls = &app.mcp_shared.calls;
    let s = calls.sessions.lock().unwrap().get(id).cloned();
    let s = s.filter(|s| s.ws == ws && s.server == server)?;
    let idle = s.used.lock().unwrap().elapsed();
    if idle > calls.limits().session {
        end_session(app, id, true);
        return None;
    }
    Some(s)
}

/// One message of a helper, read.
struct Msg {
    /// `None`: a notification
    id: Option<Value>,
    method: String,
    params: Map<String, Value>,
    /// a whole number that needs more than 64 bits stands in it
    big: bool,
    size: usize,
}

impl Msg {
    fn read(raw: &[u8]) -> Res<Msg> {
        let s = wire::shape(raw);
        if s.deep > wire::DEEP {
            return Err(unreadable());
        }
        if s.values > wire::VALUES_MAX {
            return Err(too_large("A message may hold 100,000 values at most."));
        }
        let v: Value = serde_json::from_slice(raw).map_err(|_| unreadable())?;
        let Value::Object(mut o) = v else {
            return Err(unreadable());
        };
        let id = o.remove("id");
        let id_ok =
            |v: &Value| v.as_str().is_some_and(|s| s.len() <= ID_MAX) || v.is_i64() || v.is_u64();
        let (method, params) = (o.remove("method"), o.remove("params"));
        let (Some(Value::String(method)), true) = (method, id.as_ref().is_none_or(id_ok)) else {
            return Err(unreadable());
        };
        let params = match params {
            None => Map::new(),
            Some(Value::Object(p)) => p,
            Some(_) => return Err(unreadable()),
        };
        let args_ok = params.get("arguments").is_none_or(Value::is_object);
        let call_ok = id.is_some() && params.get("name").is_some_and(Value::is_string) && args_ok;
        if method == "tools/call" && !call_ok {
            return Err(unreadable());
        }
        Ok(Msg {
            id,
            method,
            params,
            big: !s.big.is_empty(),
            size: raw.len(),
        })
    }

    fn meta(&self, k: &str) -> Option<&Value> {
        self.params.get("_meta")?.get(format!("{META}{k}"))
    }
}

enum Next {
    Say(Box<Response>),
    Wait(Waiting),
}

fn rpc(status: u16, v: Value) -> Response {
    let status = StatusCode::from_u16(status).unwrap_or(StatusCode::OK);
    (status, Json(v)).into_response()
}

fn rpc_error(
    status: u16,
    id: &Option<Value>,
    code: i64,
    message: &str,
    data: Option<Value>,
) -> Response {
    let mut e = json!({"code": code, "message": message});
    if let Some(d) = data {
        e["data"] = d;
    }
    rpc(status, json!({"jsonrpc": "2.0", "id": id, "error": e}))
}

/// The answer to a tool call the relay words itself; the model reads it.
fn tool_error(id: &Value, newer: bool, code: &Code, server: &str, call: Option<&str>) -> Value {
    let content = json!([{"type": "text", "text": code.words(server)}]);
    let r = json!({"content": content, "isError": true});
    tool_answer(id, newer, r, call, Some(code.row().0))
}

/// The one place that writes the relay's own key into an answer.
fn tool_answer(
    id: &Value,
    newer: bool,
    mut r: Value,
    call: Option<&str>,
    code: Option<&str>,
) -> Value {
    r["_meta"] = json!({KEY: {"call": call, "code": code}});
    if newer {
        r["resultType"] = "complete".into();
    }
    json!({"jsonrpc": "2.0", "id": id, "result": r})
}

fn with_call(mut r: Response, call: Option<&str>) -> Response {
    if let Some(v) = call.and_then(|c| HeaderValue::from_str(c).ok()) {
        r.headers_mut().insert("x-orch-call", v);
    }
    r
}

/// Contract 3.1 from "tool calls a minute" on, in one hold of the database: what is let in here is known to
/// `look_again` before anything can change.
#[allow(clippy::too_many_arguments)]
fn decide(
    app: &AppState,
    c: &Connection,
    l: &Limits,
    ws: &str,
    server: &str,
    h: &HeaderMap,
    m: Msg,
    arrived: Instant,
) -> Res<Next> {
    let say = |r: Response| Ok(Next::Say(Box::new(r)));
    let calls = &app.mcp_shared.calls;
    let is_call = m.method == "tools/call";
    let sent_version = head(h, "mcp-protocol-version");
    let version = m.meta("protocolVersion");
    let newer = version.is_some()
        || (sent_version.is_some_and(|v| !wire::OLDER.contains(&v)) && m.method != "initialize");
    let tool_name = m.params.get("name").and_then(Value::as_str).unwrap_or("");
    let none = json!({});
    let args = m.params.get("arguments").unwrap_or(&none);
    let ticked = shared::is_ticked(c, server, ws)?;
    let shown = if ticked { server } else { NO_SERVER };

    if m.big {
        let Some(_) = &m.id else {
            return Err(unreadable());
        };
        return say(rpc_error(
            400,
            &m.id,
            -32602,
            "A whole number in this message is too long for the relay. Send it as text.",
            None,
        ));
    }
    if is_call && !calls.count(ws, 1, l.calls) {
        if let Err(e) = write_over(c, ws, shown, m.size) {
            tracing::error!("the log of shared MCP servers cannot be written: {e}");
        }
        let id = m.id.unwrap_or_default();
        return say(rpc(
            200,
            tool_error(&id, newer, &Code::RateLimited, server, None),
        ));
    }

    let call = rand_id("mc_", 16);
    let place = shared::place(c, server)?.filter(|_| ticked);
    let tool = match &place {
        Some((url, _)) if is_call => tools::one(c, &app.key, server, url, tool_name)?,
        _ => None,
    };
    let hash = || args_hash(&args_key(&app.key), ws, server, tool_name, args);
    let refuse = |code: Code| {
        let id = m.id.clone().unwrap_or_default();
        if !is_call {
            let data = json!({"call": null, "code": code.row().0});
            return say(rpc_error(200, &m.id, 4000, &code.words(server), Some(data)));
        }
        let line = Line {
            call: &call,
            ws,
            server: shown,
            tool: if tool.is_some() { tool_name } else { NO_TOOL },
            sent: m.size,
            args: &hash(),
        };
        let ms = arrived.elapsed().as_millis() as i64;
        let (name, result, _) = code.row();
        // it is refused either way; the answer then names a call the log does not have
        if let Err(e) = write(c, &line, result, Some(name), Some(ms)) {
            tracing::error!("the log of shared MCP servers cannot be written: {e}");
        }
        let v = tool_error(&id, newer, &code, server, Some(&call));
        say(with_call(rpc(200, v), Some(&call)))
    };
    let Some((url, signin_id)) = place else {
        return match m.id {
            Some(_) => refuse(Code::NotShared),
            None => say(StatusCode::ACCEPTED.into_response()),
        };
    };
    let server_newer = tools::newer(c, server)?;

    // version and headers, then the session
    let mut session = None;
    if newer {
        if !server_newer {
            return Err(plain(
                StatusCode::BAD_REQUEST,
                "older_protocol",
                "This server speaks an older MCP version. Connect with initialize.",
            ));
        }
        if let Err((code, words, data)) =
            newer_ok(h, &m, version, sent_version, tool.as_ref(), args)
        {
            return say(rpc_error(400, &m.id, code, words, data));
        }
    } else if m.method != "initialize" && !server_newer {
        let Some(id) = h.get("mcp-session-id") else {
            return Err(plain(
                StatusCode::BAD_REQUEST,
                "no_session",
                "Connect with initialize first and send its session id.",
            ));
        };
        let id = id.to_str().unwrap_or("");
        let s = find_session(app, id, ws, server).ok_or_else(over)?;
        *s.used.lock().unwrap() = Instant::now();
        session = Some((id.to_string(), s));
    }

    let Some(id) = m.id.clone() else {
        if m.method == "notifications/cancelled" {
            if let (Some((sid, _)), Some(of)) = (&session, m.params.get("requestId")) {
                calls.cut(|r| r.session.as_ref() == Some(sid) && r.rid == *of);
            }
        }
        return say(StatusCode::ACCEPTED.into_response());
    };
    let good = |r: Value| rpc(200, json!({"jsonrpc": "2.0", "id": id, "result": r}));
    let own = |mut r: Value| {
        if newer {
            r["resultType"] = "complete".into();
            r["ttlMs"] = 0.into();
            r["cacheScope"] = "private".into();
        }
        r
    };
    let who = json!({"name": server, "version": "1"});
    let can = json!({"tools": {}});
    match m.method.as_str() {
        "server/discover" if newer => {
            return say(good(own(
                json!({"supportedVersions": [wire::NEWER], "capabilities": can,
                "_meta": {format!("{META}serverInfo"): who}}),
            )));
        }
        "initialize" if !newer => {
            let asked = m.params.get("protocolVersion").and_then(Value::as_str);
            let v = asked
                .filter(|v| wire::OLDER.contains(v))
                .unwrap_or(wire::OLDER[0]);
            let mut r = good(json!({"protocolVersion": v, "capabilities": can, "serverInfo": who}));
            if !server_newer {
                let id = begin_session(app, c, l, ws, server, &url, &signin_id)?;
                if let Ok(v) = HeaderValue::from_str(&id) {
                    r.headers_mut().insert("mcp-session-id", v);
                }
            }
            return say(r);
        }
        "ping" if !newer => return say(good(json!({}))),
        "tools/list" => {
            if m.params.contains_key("cursor") {
                return say(rpc_error(
                    200,
                    &m.id,
                    -32602,
                    "The list has one page.",
                    None,
                ));
            }
            let list = tools::all(c, &app.key, server, &url)?;
            return say(good(own(json!({ "tools": list }))));
        }
        "tools/call" => {}
        _ => {
            let status = if newer { 404 } else { 200 };
            return say(rpc_error(status, &m.id, -32601, "Method not found", None));
        }
    }

    // a tool call
    let marked = match &tool {
        Some(t) => tools::params_of(&t.schema, args),
        None => Ok(vec![]),
    };
    let Ok(marked) = marked else {
        return say(rpc_error(
            400,
            &m.id,
            -32602,
            "A whole number in the arguments is too big for this tool.",
            None,
        ));
    };
    let Some(tool) = &tool else {
        return refuse(Code::ToolOff);
    };
    let grant = Grant {
        ws: ws.into(),
        server: server.into(),
        url,
        signin_id,
        tool: tool.name.clone(),
    };
    if let Some(code) = standing(c, &grant, false) {
        return refuse(code);
    }
    let Some(place) = calls.place(ws, l) else {
        return refuse(Code::Busy);
    };
    let marked: Vec<(String, String)> = marked
        .into_iter()
        .map(|p| (p.header, tools::header_value(&p.text)))
        .collect();
    if marked.iter().map(|p| p.1.len()).sum::<usize>() > PARAMS_MAX {
        return refuse(Code::CallTooBig);
    }
    let line = Line {
        call: &call,
        ws,
        server,
        tool: &tool.name,
        sent: m.size,
        args: &hash(),
    };
    let seq = match write(c, &line, "started", None, None) {
        Ok(seq) => seq,
        Err(e) => {
            tracing::error!("the log of shared MCP servers cannot be written: {e}");
            return refuse(Code::NotLogged);
        }
    };
    let (cut, cut_rx) = watch::channel(false);
    let running = Running {
        grant: grant.clone(),
        rid: id.clone(),
        session: session.as_ref().map(|s| s.0.clone()),
        cut,
    };
    calls.running.lock().unwrap().insert(call.clone(), running);
    let job = Job {
        app: app.clone(),
        call: call.clone(),
        seq,
        id,
        newer,
        server_newer,
        args: args.clone(),
        marked,
        session,
        grant,
        arrived,
        until: arrived + l.call,
        place: Arc::new(place),
    };
    let (tx, rx) = oneshot::channel();
    let gone = HangUp {
        app: app.clone(),
        call: call.clone(),
    };
    tokio::spawn(async move {
        let place = job.place.clone();
        let body = run(Arc::new(job), cut_rx).await;
        let _ = tx.send((body, place));
    });
    Ok(Next::Wait(Waiting { rx, gone, call }))
}

type Mismatch = (i64, &'static str, Option<Value>);

/// Contract 3.3: what a newer request must carry, its headers equal to its message.
fn newer_ok(
    h: &HeaderMap,
    m: &Msg,
    version: Option<&Value>,
    sent: Option<&str>,
    tool: Option<&Tool>,
    args: &Value,
) -> Result<(), Mismatch> {
    let differ = (-32020, "The headers do not fit the message.", None);
    let caps = m.meta("clientCapabilities").is_some_and(Value::is_object);
    let (Some(version), true) = (version, caps) else {
        let words = "_meta must hold protocolVersion and clientCapabilities.";
        return Err((-32602, words, None));
    };
    if version.as_str() != sent {
        return Err(differ);
    }
    if sent != Some(wire::NEWER) {
        let data = json!({"supported": [wire::NEWER], "requested": version});
        return Err((
            -32022,
            "The relay does not know this MCP version.",
            Some(data),
        ));
    }
    let says =
        |k: &str, want: &str| head(h, k).and_then(tools::read_header).as_deref() == Some(want);
    if !says("mcp-method", &m.method) {
        return Err(differ);
    }
    if m.method != "tools/call" {
        return Ok(());
    }
    if !says("mcp-name", m.params["name"].as_str().unwrap_or("")) {
        return Err(differ);
    }
    let Some(t) = tool else { return Ok(()) };
    // too far for a header at all: said as such, after this
    let Ok(must) = tools::params_of(&t.schema, args) else {
        return Ok(());
    };
    for (_, mark) in tools::marks(&t.schema).unwrap_or_default() {
        let k = format!("mcp-param-{mark}");
        let fits = match (must.iter().find(|p| p.header == k), h.get(&k)) {
            (None, None) => true,
            (Some(p), Some(v)) => v.to_str().is_ok_and(|v| p.same(v)),
            _ => false,
        };
        if !fits {
            return Err(differ);
        }
    }
    Ok(())
}

fn begin_session(
    app: &AppState,
    c: &Connection,
    l: &Limits,
    ws: &str,
    server: &str,
    url: &str,
    signin_id: &Option<String>,
) -> Res<String> {
    let on: bool = c.query_row(
        "SELECT is_on FROM mcp_shared WHERE name=?1",
        [server],
        |r| r.get(0),
    )?;
    let calls = &app.mcp_shared.calls;
    loop {
        let oldest = {
            let m = calls.sessions.lock().unwrap();
            let mut mine: Vec<(Instant, String)> = m
                .iter()
                .filter(|(_, s)| s.ws == ws && s.server == server)
                .map(|(id, s)| (*s.used.lock().unwrap(), id.clone()))
                .collect();
            mine.sort();
            (mine.len() >= l.sessions).then(|| mine.swap_remove(0).1)
        };
        match oldest {
            Some(id) => end_session(app, &id, true),
            None => break,
        };
    }
    let id = rand_token("mcs_", 32);
    let s = Session {
        ws: ws.into(),
        server: server.into(),
        url: url.into(),
        signin_id: signin_id.clone(),
        while_off: AtomicBool::new(!on),
        used: Mutex::new(Instant::now()),
        over: AtomicBool::new(false),
        up: Default::default(),
    };
    calls
        .sessions
        .lock()
        .unwrap()
        .insert(id.clone(), Arc::new(s));
    Ok(id)
}

// ---------- one call ----------

struct Job {
    app: AppState,
    call: String,
    seq: i64,
    id: Value,
    /// how the helper talks, and how the server does
    newer: bool,
    server_newer: bool,
    args: Value,
    marked: Vec<(String, String)>,
    session: Option<(String, Arc<Session>)>,
    grant: Grant,
    arrived: Instant,
    until: Instant,
    /// kept as long as anything of the call is: also while the server hears that it is cancelled
    place: Arc<Place>,
}

enum Outcome {
    /// `content`, `structuredContent` and `isError` of the server
    Good(Value),
    Bad(Code),
}

struct Done {
    outcome: Outcome,
    received: Option<u64>,
    /// the server saw something of it, whatever the code says
    unknown: bool,
}

impl From<Code> for Done {
    fn from(c: Code) -> Done {
        Done {
            outcome: Outcome::Bad(c),
            received: None,
            unknown: false,
        }
    }
}

/// The connection a call uses, for what has to be said when it is cut: the server, its headers, the message's id.
type Line2 = Arc<Mutex<Option<(Peer, Vec<(String, String)>, Value)>>>;

/// Takes a call off the list, also when its task breaks.
struct Listed<'a>(&'a Job);

impl Drop for Listed<'_> {
    fn drop(&mut self) {
        let calls = &self.0.app.mcp_shared.calls;
        calls.running.lock().unwrap().remove(&self.0.call);
    }
}

async fn run(job: Arc<Job>, mut cut: watch::Receiver<bool>) -> Bytes {
    let listed = Listed(&job);
    let app = &job.app;
    let latch = Latch::new({
        let (app, g) = (app.clone(), job.grant.clone());
        let session = job.session.as_ref().map(|s| s.1.clone());
        move || {
            let over = session.as_ref().is_some_and(|s| s.over.load(SeqCst));
            !over && standing(&app.db.lock().unwrap(), &g, false).is_none()
        }
    });
    let line: Line2 = Default::default();
    let mut work = Box::pin(pass_on(job.clone(), latch.clone(), line.clone()));
    // a relay that stops tells the helper what is known, before the connection goes
    let leaving = async {
        app.stopping().await;
        tokio::time::sleep(crate::DRAIN / 2).await;
    };
    let got = tokio::select! {
        biased; // a cut that came first counts first: the work is not touched again
        _ = cut.wait_for(|c| *c) => None,
        _ = tokio::time::sleep_until(job.until.into()) => None,
        _ = leaving => None,
        d = &mut work => Some(d),
    };
    let mut done = match got {
        Some(d) => d,
        None if latch.shut() => not_sent(&job),
        None => {
            say_cancelled(&job, &line, work);
            Code::MaybeDone.into()
        }
    };
    let c = app.db.lock().unwrap();
    // the answer of a server that was taken away meanwhile is thrown away
    let came = !latch.shut();
    if came && (*cut.borrow() || standing(&c, &job.grant, true).is_some()) {
        done = Code::MaybeDone.into();
    }
    drop(listed);
    let (result, code) = match &done.outcome {
        Outcome::Good(r) if r["isError"] == true => ("error", None),
        Outcome::Good(_) => ("ok", None),
        Outcome::Bad(code) => (code.row().1, Some(code.row().0)),
    };
    let result = if done.unknown { "unknown" } else { result };
    let written = c.execute(
        "UPDATE mcp_shared_log SET result=?2, code=?3, ms=?4, received=?5 WHERE seq=?1",
        params![
            job.seq,
            result,
            code,
            job.arrived.elapsed().as_millis() as i64,
            done.received.map(|n| n as i64)
        ],
    );
    drop(c);
    if let Err(e) = written {
        tracing::error!("the end of a call to a shared MCP server cannot be logged: {e}");
    }
    let (id, call) = (&job.id, Some(job.call.as_str()));
    let v = match done.outcome {
        Outcome::Good(r) => tool_answer(id, job.newer, r, call, None),
        Outcome::Bad(code) => tool_error(id, job.newer, &code, &job.grant.server, call),
    };
    Bytes::from(v.to_string())
}

/// Nothing went out: what changed, or that the server was not reached.
fn not_sent(job: &Job) -> Done {
    let c = job.app.db.lock().unwrap();
    let why = standing(&c, &job.grant, false);
    why.unwrap_or(Code::Unreachable).into()
}

/// An older server hears that its call is cancelled before the connection goes; a newer one notices the connection.
fn say_cancelled(job: &Job, line: &Line2, work: impl std::future::Future + Send + 'static) {
    let Some((peer, headers, id)) = line.lock().unwrap().take().filter(|_| !job.server_newer)
    else {
        return;
    };
    tokio::spawn(async move {
        let v = json!({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": id}});
        let _ = tokio::time::timeout(ASIDE, peer.tell(&headers, &v)).await;
        drop(work);
    });
}

async fn pass_on(job: Arc<Job>, latch: Arc<Latch>, line: Line2) -> Done {
    let (app, server) = (&job.app, job.grant.server.as_str());
    let access = match shared::access(app, server).await {
        Ok(a) => a,
        Err(w) => return code_of(w).into(),
    };
    if job.grant.signin_id.as_ref() != Some(&access.signin_id) {
        return not_sent(&job);
    }
    let Ok(peer) = Peer::dial(app, &job.grant.url, access.clone()).await else {
        return Code::Unreachable.into();
    };
    let mut params = json!({"name": job.grant.tool, "arguments": job.args});
    let (peer, access, headers) = match &job.session {
        None if job.server_newer => {
            params["_meta"] = wire::own_meta();
            let mut h = wire::newer_headers("tools/call");
            h.push(("mcp-name".into(), tools::header_value(&job.grant.tool)));
            h.extend(job.marked.iter().cloned());
            (peer, access, h)
        }
        None => return Code::Unreachable.into(),
        Some((_, s)) => match opened(&job, s, peer, access).await {
            Ok((peer, access, o)) => {
                let h = wire::older_headers(&o.version, o.session.as_deref());
                (peer, access, h)
            }
            Err(d) => return d,
        },
    };
    // what may not come back: known now, because a sign-in that ends meanwhile is forgotten here but still works there
    let mut hide = shared::hidden(app, server);
    hide.push(access.bare().into());
    let up = headers.iter().find(|h| h.0 == "mcp-session-id");
    hide.extend(
        up.map(|h| h.1.clone())
            .filter(|s| s.len() >= shared::KEY_MIN),
    );
    let msg = wire::ask_msg("tools/call", params);
    let id = msg["id"].clone();
    *line.lock().unwrap() = Some((peer.clone(), headers.clone(), id.clone()));
    let Ok(r) = peer.send(&headers, Some((&msg, latch.clone()))).await else {
        return if latch.shut() {
            not_sent(&job)
        } else {
            Code::MaybeDone.into()
        };
    };
    let status = r.status().as_u16();
    match status {
        401 => {
            let code = match shared::after_401(app, server, access).await {
                After401::Renewed => Code::SigninRenewed,
                After401::SigninNeeded => Code::SigninNeeded,
                After401::Unreachable => Code::Unreachable,
            };
            return Done {
                unknown: true,
                ..code.into()
            };
        }
        403 => return Code::AccountRefused.into(),
        300..=399 => return Code::ServerError("it moved to another address".into()).into(),
        404 if headers.iter().any(|h| h.0 == "mcp-session-id") => {
            if let Some((sid, _)) = &job.session {
                // its own calls are cut with it, this one too: that is `maybe_done`
                end_session(app, sid, false);
            }
            return Code::MaybeDone.into();
        }
        500.. => return Code::MaybeDone.into(),
        _ => {}
    }
    let mut reader = match Reader::new(r) {
        Ok(r) => r,
        Err(_) => return Code::MaybeDone.into(),
    };
    let outcome = read_answer(&job, &peer, &headers, &id, &mut reader, status).await;
    if outcome == Err(Code::AsksPerson) {
        say_cancelled(&job, &line, async {});
    }
    hide.extend(shared::hidden(app, server)); // renewed while it ran
    let outcome = match outcome {
        Ok(mut v) => {
            shared::hide(&mut v, &hide);
            Outcome::Good(v)
        }
        Err(Code::ServerError(text)) => {
            let mut v = Value::String(text);
            shared::hide(&mut v, &hide);
            let text = v.as_str().unwrap_or("").chars().take(TEXT_MAX).collect();
            Outcome::Bad(Code::ServerError(text))
        }
        Err(code) => Outcome::Bad(code),
    };
    Done {
        outcome,
        received: Some(reader.read),
        unknown: false,
    }
}

/// Contract 4.4: of all messages of the server only the answer to this call, and of that only its three parts.
async fn read_answer(
    job: &Job,
    peer: &Peer,
    headers: &[(String, String)],
    id: &Value,
    reader: &mut Reader,
    status: u16,
) -> Result<Value, Code> {
    let mut pings = 0;
    let last = loop {
        let m = match reader.next().await {
            Ok(Some(m)) => m,
            Ok(None) | Err(Broke::Lost) => return Err(Code::MaybeDone),
            Err(Broke::TooBig) => return Err(Code::AnswerTooBig),
        };
        if wire::answers(&m, id) {
            break m;
        }
        let asks = m.get("method").is_some() && m.get("id").is_some_and(|i| !i.is_null());
        if !asks {
            continue;
        }
        if m["method"] != "ping" {
            return Err(Code::AsksPerson);
        }
        pings += 1;
        if !job.server_newer && pings <= PINGS_MAX {
            let (peer, headers) = (peer.clone(), headers.to_vec());
            let pong = json!({"jsonrpc": "2.0", "id": m["id"], "result": {}});
            tokio::spawn(async move {
                let _ = tokio::time::timeout(ASIDE, peer.tell(&headers, &pong)).await;
            });
        }
    };
    if let Some(e) = last.get("error").filter(|e| e.is_object()) {
        let text = e["message"].as_str().unwrap_or("no reason given");
        return Err(Code::ServerError(text.into()));
    }
    let Some(r) = last.get("result").filter(|r| r.is_object() && status < 400) else {
        return Err(Code::MaybeDone);
    };
    match r.get("resultType") {
        None => {}
        Some(t) if t == "complete" => {}
        Some(t) if t == "input_required" => return Err(Code::AsksPerson),
        Some(_) => return Err(Code::MaybeDone),
    }
    let mut parts = match r.get("content") {
        None => vec![],
        Some(Value::Array(a)) => a.clone(),
        Some(_) => return Err(Code::MaybeDone),
    };
    parts.retain(|p| p["type"].is_string());
    for o in parts.iter_mut().filter_map(Value::as_object_mut) {
        o.remove("_meta");
        o.remove("annotations");
    }
    let mut out = json!({ "content": parts });
    if let Some(s) = r.get("structuredContent") {
        out["structuredContent"] = s.clone();
    }
    if let Some(e) = r.get("isError").filter(|e| e.is_boolean()) {
        out["isError"] = e.clone();
    }
    Ok(out)
}

/// The real server's session of this one, opened by its first tool call. On a task of its own: a helper that hangs up
/// leaves none behind that nobody knows. That task keeps the call's place, so hanging up again and again does not open more
/// at once than the limit lets in.
async fn opened(
    job: &Job,
    s: &Arc<Session>,
    peer: Peer,
    access: Access,
) -> Result<(Peer, Access, Opened), Done> {
    let app = &job.app;
    let (mut peer, mut access) = (peer, access);
    for again in [true, false] {
        let (s2, p, a) = (s.clone(), peer.clone(), access.clone());
        let place = job.place.clone();
        let opening = tokio::spawn(async move {
            let _place = place;
            let mut up = s2.up.lock().await;
            if let Some((_, o)) = &*up {
                return Ok(o.clone());
            }
            if s2.over.load(SeqCst) {
                return Err(0);
            }
            let o = tokio::time::timeout(OPEN, wire::open(&p)).await;
            let o = o.unwrap_or(Err(0))?;
            *up = Some((a, o.clone()));
            Ok(o)
        });
        match opening.await.unwrap_or(Err(0)) {
            Ok(o) => return Ok((peer, access, o)),
            Err(401) => {}
            Err(_) => return Err(Code::Unreachable.into()),
        }
        // this was not the call yet: with a renewed sign-in the session may be opened once more
        match shared::after_401(app, &s.server, access.clone()).await {
            After401::Renewed if again => {}
            After401::Unreachable => return Err(Code::Unreachable.into()),
            _ => return Err(Code::SigninNeeded.into()),
        }
        let renewed = shared::access(app, &s.server).await;
        let renewed = renewed.map_err(|w| Done::from(code_of(w)))?;
        if renewed.signin_id != access.signin_id {
            return Err(Code::Unreachable.into());
        }
        access = renewed;
        peer = peer.with(access.clone());
    }
    Err(Code::SigninNeeded.into())
}

// ---------- handing the answer over (contract section 5) ----------

/// The workspace hung up: its call is cut.
struct HangUp {
    app: AppState,
    call: String,
}

impl Drop for HangUp {
    fn drop(&mut self) {
        let calls = &self.app.mcp_shared.calls;
        if let Some(r) = calls.running.lock().unwrap().get(&self.call) {
            r.cut.send_replace(true);
        }
    }
}

struct Waiting {
    rx: oneshot::Receiver<(Bytes, Arc<Place>)>,
    gone: HangUp,
    call: String,
}

/// An answer on its way, in pieces. It keeps the call's place until the last piece is taken; after a minute both go.
struct Hand(Arc<Mutex<Held>>);

struct Held {
    left: Option<(Bytes, Arc<Place>)>,
    /// every piece was taken
    all: bool,
}

impl Hand {
    fn new(body: Bytes, place: Arc<Place>, most: Duration) -> Hand {
        let held = Arc::new(Mutex::new(Held {
            left: Some((body, place)),
            all: false,
        }));
        let later = Arc::downgrade(&held);
        tokio::spawn(async move {
            tokio::time::sleep(most).await;
            if let Some(h) = later.upgrade() {
                h.lock().unwrap().left = None;
            }
        });
        Hand(held)
    }
}

impl Stream for Hand {
    type Item = std::io::Result<Bytes>;

    fn poll_next(self: Pin<&mut Self>, _: &mut Context<'_>) -> Poll<Option<Self::Item>> {
        let mut h = self.0.lock().unwrap();
        if h.all {
            return Poll::Ready(None);
        }
        let Some((left, _)) = &mut h.left else {
            return Poll::Ready(Some(Err(std::io::Error::other("too slow"))));
        };
        let n = left.len().min(PIECE);
        // a copy: a slice that waits to be sent would keep the whole answer in memory after its place is free
        let piece = Bytes::copy_from_slice(&left.split_to(n));
        if left.is_empty() {
            h.all = true;
        }
        Poll::Ready(Some(Ok(piece)))
    }
}

async fn wait(w: Waiting, l: &Limits, arrived: Instant, streams: bool) -> Response {
    let Waiting { mut rx, gone, call } = w;
    let first = arrived + l.alive;
    let got = tokio::select! {
        biased;
        r = &mut rx => Some(r),
        _ = tokio::time::sleep_until(first.into()), if streams => None,
    };
    let r = match got {
        Some(Ok((body, place))) => {
            let len = body.len();
            let body = Body::from_stream(Hand::new(body, place, l.hand_over));
            let kind = HeaderValue::from_static("application/json");
            let head = [
                (header::CONTENT_TYPE, kind),
                (header::CONTENT_LENGTH, HeaderValue::from(len)),
            ];
            (head, body).into_response()
        }
        // its task broke: the log line stays open and becomes `unknown` at the next start
        Some(Err(_)) => internal("a call to a shared MCP server broke").into_response(),
        None => {
            let s = Beats {
                rx,
                gone,
                next: first,
                every: l.alive,
                hand_over: l.hand_over,
                hand: None,
            };
            let body = Body::from_stream(futures_util::stream::unfold(s, Beats::next));
            let head = [
                (header::CONTENT_TYPE.as_str(), "text/event-stream"),
                ("x-accel-buffering", "no"),
            ];
            (head, body).into_response()
        }
    };
    with_call(r, Some(&call))
}

/// A stream that only says it is alive until the one answer comes.
struct Beats {
    rx: oneshot::Receiver<(Bytes, Arc<Place>)>,
    /// dropped with the stream: a helper that hangs up cuts its call
    #[allow(dead_code)]
    gone: HangUp,
    next: Instant,
    every: Duration,
    hand_over: Duration,
    hand: Option<Hand>,
}

impl Beats {
    async fn next(mut self) -> Option<(std::io::Result<Bytes>, Beats)> {
        if self.hand.is_none() {
            tokio::select! {
                biased;
                r = &mut self.rx => {
                    let Ok((body, place)) = r else {
                        return Some((Err(std::io::Error::other("broken")), self));
                    };
                    let event = [b"data: ".as_slice(), &body, b"\n\n"].concat();
                    self.hand = Some(Hand::new(event.into(), place, self.hand_over));
                }
                _ = tokio::time::sleep_until(self.next.into()) => {
                    self.next += self.every;
                    return Some((Ok(Bytes::from_static(b": waiting\n\n")), self));
                }
            }
        }
        let piece = self.hand.as_mut()?.next().await?;
        Some((piece, self))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Big(Vec<u8>, Arc<AtomicBool>);

    impl AsRef<[u8]> for Big {
        fn as_ref(&self) -> &[u8] {
            &self.0
        }
    }

    impl Drop for Big {
        fn drop(&mut self) {
            self.1.store(true, SeqCst);
        }
    }

    #[tokio::test]
    async fn an_answer_nobody_takes_leaves_the_memory_with_its_place() {
        let live = Live::default();
        let place = Arc::new(live.place("w", &live.limits()).unwrap());
        let freed = Arc::new(AtomicBool::new(false));
        let body = Bytes::from_owner(Big(vec![7; 3 * PIECE], freed.clone()));
        let mut hand = Hand::new(body, place, Duration::from_millis(50));
        let waits = hand.next().await.unwrap().unwrap();
        assert!(!freed.load(SeqCst) && !live.places.lock().unwrap().is_empty());
        tokio::time::sleep(Duration::from_millis(300)).await;
        assert!(
            freed.load(SeqCst),
            "a piece on its way keeps the whole answer"
        );
        assert!(live.places.lock().unwrap().is_empty());
        assert_eq!(waits.len(), PIECE);
        assert!(hand.next().await.unwrap().is_err());
    }
}
