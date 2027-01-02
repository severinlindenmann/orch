//! Live words (ORCH-7021, relay-api.md "Live words"): what a workspace's helper writes as its answer to a phone's
//! text, line by line, so the person reads the first line seconds before the whole answer is there.
//!
//! - `POST /v1/live-words` (workspace auth) takes an ordinary `orch.msg/1` text with `body.live`, through the same
//!   signature gate, schema and reach rule as a message. Only the one device that wrote the text in `reply_to`
//!   gets the words, on its open `/v1/feed/live` (`event: words`).
//! - Nothing is stored, pushed or logged: the newest words of a workspace for a device stand here in memory and
//!   are gone `KEPT` after the last call. The record is the message that follows.
use crate::api::parse_body;
use crate::auth;
use crate::error::*;
use crate::rules;
use crate::state::AppState;
use crate::util::now;
use axum::body::Bytes;
use axum::extract::State;
use axum::http::{HeaderMap, StatusCode};
use axum::Json;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

/// Calls per workspace and minute, apart from its messages (a helper sends at most three a second).
const PER_MINUTE: u32 = 400;
/// Words without a new call are forgotten after this long (the workspace calls again every 30 s).
const KEPT: Duration = Duration::from_secs(90);
/// A text older than this (seconds) is not answered live.
const ANSWERS_FOR: i64 = 3600;

static CALLS: OnceLock<crate::partners::Minutes> = OnceLock::new();

struct Words {
    /// the workspace's own count: an older call that comes late changes nothing
    n: i64,
    /// this relay's count: what a stream has sent already
    seq: u64,
    at: Instant,
    data: Value,
}

/// (device, workspace) -> its newest words, and the count that wakes the open streams.
pub struct Live {
    words: Mutex<HashMap<(String, String), Words>>,
    pub tick: tokio::sync::watch::Sender<u64>,
}

impl Default for Live {
    fn default() -> Self {
        Live {
            words: Default::default(),
            tick: tokio::sync::watch::Sender::new(0),
        }
    }
}

impl Live {
    /// Forget what nobody renewed (with the relay's hourly tidying too, when no new words come).
    pub fn purge(&self) {
        let mut w = self.words.lock().unwrap_or_else(|e| e.into_inner());
        w.retain(|_, x| x.at.elapsed() < KEPT);
    }

    fn put(&self, device: &str, ws: &str, n: i64, data: Value) {
        let mut w = self.words.lock().unwrap_or_else(|e| e.into_inner());
        w.retain(|_, x| x.at.elapsed() < KEPT);
        let k = (device.to_string(), ws.to_string());
        if w.get(&k).is_some_and(|x| x.n >= n) {
            return;
        }
        let seq = *self.tick.borrow() + 1;
        let at = Instant::now();
        w.insert(k, Words { n, seq, at, data });
        self.tick.send_replace(seq); // under the lock: the counts go up in order
    }

    /// The words for `device` that came after `seen`, oldest first: (count, workspace, event data).
    pub fn after(&self, device: &str, seen: u64) -> Vec<(u64, String, Value)> {
        let w = self.words.lock().unwrap_or_else(|e| e.into_inner());
        let mut out: Vec<_> = w
            .iter()
            .filter(|((d, _), x)| d == device && x.seq > seen && x.at.elapsed() < KEPT)
            .map(|((_, ws), x)| (x.seq, ws.clone(), x.data.clone()))
            .collect();
        out.sort_by_key(|x| x.0);
        out
    }
}

/// Did `device` itself write the text `id` to `ws`, a short time ago?
fn asked_by(c: &Connection, id: &str, device: &str, ws: &str) -> rusqlite::Result<bool> {
    let at: Option<i64> = c
        .query_row(
            "SELECT stored_at FROM messages WHERE id=?1 AND from_addr=?2 AND to_addr=?3",
            params![id, device, ws],
            |r| r.get(0),
        )
        .optional()?;
    Ok(at.is_some_and(|t| now() - t <= ANSWERS_FOR))
}

/// `POST /v1/live-words`.
pub async fn post(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let mut msg = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let me = auth::workspace(&c, &h)?;
    if !crate::partners::window(&CALLS, &app.cfg.public_url, &me, 1, PER_MINUTE) {
        return Err(ApiError {
            status: StatusCode::TOO_MANY_REQUESTS,
            code: "rate_limited",
            message: "Too many live words at once. Try again in a minute.".into(),
        });
    }
    if msg["from"].as_str() != Some(&me) {
        return Err(forbidden("`from` must be the authenticated workspace."));
    }
    let gate = crate::signgate::check(&c, &me, &mut msg)?;
    rules::validate_schema(&msg).map_err(invalid)?;
    let to = msg["to"].as_str().unwrap_or("").to_string();
    let only = |k: &String| matches!(k.as_str(), "text" | "general" | "live");
    let plain = msg["type"] == "text"
        && msg["body"]["general"] == true
        && msg["ticket"].is_null()
        && msg["body"].as_object().is_some_and(|b| b.keys().all(only));
    let (Some(n), true, true) = (
        msg["body"]["live"]["n"].as_i64(),
        plain,
        to.starts_with("ph_"),
    ) else {
        return Err(invalid(
            "Live words are a General text to one phone with `body.live.n`.",
        ));
    };
    let mut msg = rules::authorize(&c, &app.key, &me, msg)?;
    if let crate::signgate::Gate::Signed { envelope, .. } = gate {
        msg["envelope"] = envelope; // the phone checks it as on every message
    }
    let asked = msg["reply_to"].as_str().unwrap_or("").to_string();
    if !asked_by(&c, &asked, &to, &me)? {
        return Err(not_allowed(
            "Live words go only to the phone that wrote the text they answer.",
        ));
    }
    drop(c);
    let over = msg["body"]["live"]["end"] == true;
    let text = if over {
        json!("")
    } else {
        msg["body"]["text"].clone()
    };
    let data = json!({"workspace": me, "reply_to": asked, "text": text, "at": msg["created_at"],
        "message": msg});
    app.live_words.put(&to, &me, n, data);
    Ok((StatusCode::OK, Json(json!({}))))
}
