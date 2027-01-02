//! How long a push takes to reach the phone (ORCH-7021, relay-api.md "Push times"): the relay notes when it handed
//! a push on, the device says when it had it, and only the milliseconds are kept, 30 days, per workspace.
//!
//! - The web app's worker calls while it shows the notification: the relay's own clock counts.
//! - The iPhone app says it the next time it is open, with the time iOS delivered the notification.
use crate::auth;
use crate::error::*;
use crate::state::AppState;
use crate::util::now;
use axum::extract::{Query, State};
use axum::http::HeaderMap;
use axum::routing::get;
use axum::{Json, Router};
use rusqlite::{params, Connection};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::Mutex;
use time::OffsetDateTime;

const KEPT_SECS: i64 = 30 * 86400;
/// A push whose device says nothing within a day is forgotten.
const WAIT_MS: i64 = 86_400_000;
const WAITING_MAX: usize = 20_000;

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS push_times(at INTEGER NOT NULL, ws TEXT NOT NULL, kind TEXT NOT NULL,
            ms INTEGER NOT NULL);
         CREATE INDEX IF NOT EXISTS push_times_ws ON push_times(ws, at);",
    )
}

pub fn purge(c: &Connection) -> rusqlite::Result<usize> {
    c.execute("DELETE FROM push_times WHERE at<?1", [now() - KEPT_SECS])
}

fn now_ms() -> i64 {
    (OffsetDateTime::now_utc().unix_timestamp_nanos() / 1_000_000) as i64
}

/// (message, device) -> (workspace, "web" or "app", when it was handed on), only here in memory.
#[derive(Default)]
pub struct Waiting(Mutex<HashMap<(String, String), (String, &'static str, i64)>>);

impl Waiting {
    /// The push of message `id` goes out to these devices now.
    pub fn sent<'a>(
        &self,
        id: &str,
        ws: &str,
        kind: &'static str,
        devices: impl Iterator<Item = &'a String>,
    ) {
        let t = now_ms();
        let mut w = self.0.lock().unwrap_or_else(|e| e.into_inner());
        if w.len() >= WAITING_MAX {
            w.retain(|_, x| t - x.2 < WAIT_MS);
        }
        for d in devices {
            if w.len() < WAITING_MAX {
                w.insert((id.to_string(), d.clone()), (ws.to_string(), kind, t));
            }
        }
    }
}

pub fn device_router() -> Router<AppState> {
    Router::new().route("/v1/phone/push-seen", get(seen))
}

/// `GET /v1/phone/push-seen?id=<message id>&at=<ms>` (device auth): this device has the push. `at` = when, for a
/// device that says it later; counts once.
async fn seen(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let (pid, _, _) = auth::phone(&c, &h)?;
    let t = now_ms();
    let at = match q.get("at") {
        Some(v) => v
            .parse::<i64>()
            .map_err(|_| invalid("`at` must be a time in milliseconds."))?
            .min(t),
        None => t,
    };
    let id = q.get("id").cloned().unwrap_or_default();
    let got = {
        let mut w = app
            .pushes_waiting
            .0
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        w.remove(&(id, pid))
    };
    if let Some((ws, kind, sent)) = got {
        // the phone's clock may be a little behind the relay's
        let ms = (at - sent).max(0);
        if ms < WAIT_MS {
            c.execute(
                "INSERT INTO push_times(at,ws,kind,ms) VALUES(?1,?2,?3,?4)",
                params![now(), ws, kind, ms],
            )?;
        }
    }
    Ok(Json(json!({})))
}

/// `GET /v1/push-times` (workspace auth): its pushes of the last 30 days, per kind: `{count, median_ms, p90_ms, max_ms}`.
pub async fn times(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let me = auth::workspace(&c, &h)?;
    let mut out = json!({"days": KEPT_SECS / 86400});
    for kind in ["web", "app"] {
        let ms: Vec<i64> = c
            .prepare_cached(
                "SELECT ms FROM push_times WHERE ws=?1 AND kind=?2 AND at>=?3 ORDER BY ms",
            )?
            .query_map(params![me, kind, now() - KEPT_SECS], |r| r.get(0))?
            .collect::<Result<_, _>>()?;
        out[kind] = summary(&ms);
    }
    Ok(Json(out))
}

/// `ms` in rising order.
fn summary(ms: &[i64]) -> Value {
    let Some(last) = ms.last() else {
        return json!({"count": 0});
    };
    let at = |p: usize| ms[(ms.len() * p).div_ceil(100).max(1) - 1];
    json!({"count": ms.len(), "median_ms": at(50), "p90_ms": at(90), "max_ms": last})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_numbers_of_a_few_pushes() {
        assert_eq!(summary(&[]), json!({"count": 0}));
        assert_eq!(
            summary(&[700]),
            json!({"count": 1, "median_ms": 700, "p90_ms": 700, "max_ms": 700})
        );
        let ten: Vec<i64> = (1..=10).map(|n| n * 100).collect();
        assert_eq!(
            summary(&ten),
            json!({"count": 10, "median_ms": 500, "p90_ms": 900, "max_ms": 1000})
        );
    }
}
