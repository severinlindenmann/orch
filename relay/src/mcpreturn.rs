//! The answer of an MCP sign-in on its way back through the relay (ORCH-4621, contracts/mcp-return.md section 6).
//! The workspace says first which answer it waits for, by the hash of its `state`; the person's browser brings the
//! answer to the public page; the workspace fetches it. Everything lives in memory for at most ten minutes: no
//! database, no message, no log line. A restart forgets it and the person signs in again.
use crate::api::parse_body;
use crate::auth;
use crate::error::*;
use crate::mcpclient::{server_ok, workspace_ok, TEAM};
use crate::state::AppState;
use crate::util::*;
use axum::body::Bytes;
use axum::extract::rejection::PathRejection;
use axum::extract::{Path, Query, State};
use axum::http::{header, HeaderMap, Method, StatusCode, Uri};
use axum::response::{IntoResponse, Response};
use axum::Json;
use base64::Engine;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};
use tokio::sync::Notify;

/// How long a sign-in may take, as in the workspace (mcpoauth.PENDING_SECONDS).
pub const WAIT: Duration = Duration::from_secs(600);
/// After the workspace fetched the answer, it can fetch it again this long (a lost reply).
pub const AGAIN: Duration = Duration::from_secs(60);
/// How many answers one workspace may wait for at once.
pub const OPEN_MAX: usize = 20;
/// The longest answer taken.
pub const QUERY_MAX: usize = 8 * 1024;

struct Waiting {
    server: String,
    until: Instant,
    answer: Option<String>,
}

/// (workspace, hash of the state) -> the sign-in it waits for; and the signal that an answer came (its own, so the
/// relay's other traffic never wakes these waits).
#[derive(Default)]
pub struct Live(Mutex<HashMap<(String, String), Waiting>>, Notify);

impl Live {
    fn open(&self) -> std::sync::MutexGuard<'_, HashMap<(String, String), Waiting>> {
        let mut m = self.0.lock().unwrap();
        let now = Instant::now();
        m.retain(|_, w| w.until > now);
        m
    }

    pub(crate) fn register(&self, ws: &str, server: &str, hash: &str, wait: Duration) -> Res<()> {
        let mut m = self.open();
        let key = (ws.to_string(), hash.to_string());
        if m.contains_key(&key) {
            return Err(conflict("This sign-in is already waiting."));
        }
        if m.keys().filter(|(w, _)| w == ws).count() >= OPEN_MAX {
            return Err(limited_now());
        }
        m.insert(
            key,
            Waiting {
                server: server.into(),
                until: Instant::now() + wait,
                answer: None,
            },
        );
        Ok(())
    }

    /// Takes the browser's answer when this workspace waits for it. The first one stays.
    fn take(&self, ws: &str, server: &str, query: &str) -> Option<Instant> {
        let state = state_of(query)?;
        let mut m = self.open();
        let w = m.get_mut(&(ws.to_string(), sha256_hex(state.as_bytes())))?;
        if w.server != server || w.answer.is_some() {
            return None;
        }
        w.answer = Some(query.to_string());
        Some(w.until)
    }

    /// `None`: nothing waits under this hash. `Some(None)`: no answer yet.
    pub(crate) fn fetch(&self, ws: &str, hash: &str) -> Option<Option<String>> {
        let mut m = self.open();
        let w = m.get_mut(&(ws.to_string(), hash.to_string()))?;
        if w.answer.is_some() {
            w.until = w.until.min(Instant::now() + AGAIN);
        }
        Some(w.answer.clone())
    }

    /// Ends when an answer came, whoever waits for it.
    pub(crate) fn arrived(&self) -> tokio::sync::futures::Notified<'_> {
        self.1.notified()
    }

    pub(crate) fn drop_one(&self, ws: &str, hash: &str) -> bool {
        self.open()
            .remove(&(ws.to_string(), hash.to_string()))
            .is_some()
    }
}

fn limited_now() -> ApiError {
    ApiError {
        status: StatusCode::TOO_MANY_REQUESTS,
        code: "rate_limited",
        message: "This workspace waits for too many answers. Try again in ten minutes.".into(),
    }
}

/// The `state` of an answer that can be one: short enough, no name twice, and a code or an error in it.
fn state_of(query: &str) -> Option<String> {
    if query.len() > QUERY_MAX {
        return None;
    }
    let mut seen = HashSet::new();
    let (mut state, mut answer) = (None, false);
    for (k, v) in url::form_urlencoded::parse(query.as_bytes()) {
        if !seen.insert(k.to_string()) {
            return None;
        }
        match k.as_ref() {
            "state" => state = Some(v.into_owned()),
            "code" | "error" => answer = answer || !v.is_empty(),
            _ => {}
        }
    }
    state.filter(|s| answer && !s.is_empty())
}

fn hash_ok(s: &str) -> bool {
    s.len() == 64 && s.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
}

/// `POST /v1/mcp/returns {state_hash, server}`: this workspace waits for that answer.
pub async fn register(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let me = auth::workspace(&app.db.lock().unwrap(), &h)?;
    let v = parse_body(&body)?;
    let (hash, server) = (
        v["state_hash"].as_str().unwrap_or(""),
        v["server"].as_str().unwrap_or(""),
    );
    if !hash_ok(hash) || !server_ok(server) {
        return Err(invalid(
            "Send `state_hash` (64 hex characters) and `server` (32 hex characters).",
        ));
    }
    app.mcp_returns.register(&me, server, hash, WAIT)?;
    Ok((
        StatusCode::CREATED,
        Json(json!({"expires_in": WAIT.as_secs()})),
    ))
}

/// `GET /v1/mcp/returns/<state_hash>?wait=0..25`: the answer (200), none yet (204), or nothing waits (404).
pub async fn fetch(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(hash): Path<String>,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Response> {
    let wait = q.get("wait").and_then(|w| w.parse::<u64>().ok());
    let deadline = Instant::now() + Duration::from_secs(wait.unwrap_or(0).min(25));
    loop {
        let notified = app.mcp_returns.1.notified();
        tokio::pin!(notified);
        notified.as_mut().enable();
        // asked again each time: a workspace the admin removed meanwhile gets nothing
        let me = auth::workspace(&app.db.lock().unwrap(), &h)?;
        match app.mcp_returns.fetch(&me, &hash) {
            None => return Err(not_found("No such sign-in is waiting.")),
            Some(Some(query)) => {
                return Ok((
                    [(header::CACHE_CONTROL, "no-store")],
                    Json(json!({ "query": query })),
                )
                    .into_response())
            }
            Some(None) if Instant::now() >= deadline => {
                return Ok(StatusCode::NO_CONTENT.into_response())
            }
            Some(None) => {}
        }
        tokio::select! {
            _ = &mut notified => {}
            _ = tokio::time::sleep_until(deadline.into()) => {}
            _ = app.stopping() => return Ok(StatusCode::NO_CONTENT.into_response()),
        }
    }
}

/// `DELETE /v1/mcp/returns/<state_hash>`: fetched, or the person cancelled.
pub async fn remove(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(hash): Path<String>,
) -> Res<StatusCode> {
    let me = auth::workspace(&app.db.lock().unwrap(), &h)?;
    if app.mcp_returns.drop_one(&me, &hash) {
        Ok(StatusCode::NO_CONTENT)
    } else {
        Err(not_found("No such sign-in is waiting."))
    }
}

/// `GET /mcp/return/<workspace>/<server>?code=…&state=…` (public): where the provider sends the person's browser.
/// `team` in the workspace's place: the admin's own sign-in to a shared server (mcpshared.rs).
/// Never a redirect, and nothing of the address is shown.
pub async fn landing(
    State(app): State<AppState>,
    method: Method,
    at: Result<Path<(String, String)>, PathRejection>,
    uri: Uri,
) -> Response {
    let at = at.ok().map(|Path(p)| p);
    let Some((ws, server)) = at.filter(|(w, s)| (workspace_ok(w) || w == TEAM) && server_ok(s))
    else {
        return crate::api::not_found_page(uri).await;
    };
    if method != Method::GET {
        return page(StatusCode::GONE); // a HEAD (a link check) uses nothing up
    }
    match app
        .mcp_returns
        .take(&ws, &server, uri.query().unwrap_or(""))
    {
        Some(until) => {
            app.mcp_returns.1.notify_waiters();
            // an answer nobody fetches leaves the memory on time, not at the next call
            let a = app.clone();
            tokio::spawn(async move {
                tokio::time::sleep_until((until + Duration::from_millis(50)).into()).await;
                drop(a.mcp_returns.open());
            });
            page(StatusCode::OK)
        }
        None => page(StatusCode::GONE),
    }
}

const TAKEN: [&str; 3] = [
    "Go back to orch",
    "orch goes on with the sign-in. You can close this page.",
    "You did not start this sign-in in orch yourself? Then take away orch’s access in the settings of that service.",
];
const GONE: [&str; 3] = [
    "This sign-in is not waiting any more",
    "It was used already or took longer than 10 minutes.",
    "Go back to orch and press Sign in again.",
];

/// One of the two fixed pages: the visitor page with other words.
fn html(words: &[&str; 3]) -> String {
    let [title, first, second] = words;
    crate::api::not_available()
        .replacen("Page not available", title, 1)
        .replacen("This page isn’t available", title, 1)
        .replacen(
            "Check the link or ask the sender for a new one.",
            &format!("{first}<br><br>{second}"),
            1,
        )
}

fn page(status: StatusCode) -> Response {
    static PAGES: OnceLock<[String; 3]> = OnceLock::new();
    let [taken, gone, csp] = PAGES.get_or_init(|| {
        let taken = html(&TAKEN);
        let style = taken
            .split_once("<style>")
            .and_then(|(_, r)| r.split_once("</style>"))
            .map_or("", |(s, _)| s);
        let hash = base64::engine::general_purpose::STANDARD.encode(Sha256::digest(style));
        let csp = format!(
            "default-src 'none'; style-src 'sha256-{hash}'; img-src 'self'; form-action 'none'; \
             frame-ancestors 'none'; base-uri 'none'"
        );
        [taken, html(&GONE), csp]
    });
    let body = if status == StatusCode::OK {
        taken
    } else {
        gone
    };
    (
        status,
        [
            (header::CONTENT_TYPE, "text/html; charset=utf-8"),
            (header::CACHE_CONTROL, "no-store"),
            (header::REFERRER_POLICY, "no-referrer"),
            (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
            (header::CONTENT_SECURITY_POLICY, csp.as_str()),
        ],
        body.as_str(),
    )
        .into_response()
}

#[cfg(test)]
mod tests {
    use super::*;

    const WS: &str = "ws_abc1234567";
    const SERVER: &str = "89a8000a68d759c68bfaeab5056d6734";

    #[test]
    fn an_entry_ends_on_time_with_its_answer() {
        let l = Live::default();
        let hash = sha256_hex(b"s1");
        l.register(WS, SERVER, &hash, Duration::from_secs(30))
            .unwrap();
        assert!(l.take(WS, SERVER, "code=c&state=s1").unwrap() <= Instant::now() + AGAIN);
        assert!(l.fetch(WS, &hash).unwrap().is_some());
        // its time is over: set, not slept, so a slow computer cannot end it before the two looks above
        l.0.lock().unwrap().values_mut().next().unwrap().until = Instant::now();
        assert!(l.fetch(WS, &hash).is_none());
        assert!(l.0.lock().unwrap().is_empty());
    }

    #[test]
    fn a_fetched_answer_stays_a_minute_at_most() {
        let l = Live::default();
        let hash = sha256_hex(b"s1");
        l.register(WS, SERVER, &hash, WAIT).unwrap();
        l.take(WS, SERVER, "code=c&state=s1").unwrap();
        l.fetch(WS, &hash);
        let m = l.0.lock().unwrap();
        assert!(m.values().next().unwrap().until <= Instant::now() + AGAIN);
    }
}
