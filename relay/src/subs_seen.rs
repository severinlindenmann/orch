//! What a workspace may see of the subscribers that listen to it (relay-api.md "Subscribers seen by a
//! workspace", ORCH-4577): `GET /v1/subscribers`, read-only, workspace auth.
//!
//! Only subscribers whose current scope holds the calling workspace are listed, and of each only its name, what it
//! receives, how it gets it (push or pull) and the deliveries of THIS workspace's events. Never the token, the push
//! address or secret, the subscriber's workspace and group lists, its rights or anything of another workspace's
//! events. The state, the last good delivery and the failures in a row are worked out from this workspace's own
//! delivery rows only, so they say nothing about traffic of other workspaces. A delivery's result is a status
//! class, never the receiver's raw answer or error text (it can echo the push address).

use crate::auth;
use crate::error::*;
use crate::state::AppState;
use crate::subs::{self, Kinds};
use crate::util::*;
use axum::extract::State;
use axum::http::HeaderMap;
use axum::Json;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};

/// Delivery rows kept per subscriber and workspace, and for how long (the page shows the last three days).
pub const KEEP_PER_WS: i64 = 50;
pub const KEEP_SECS: i64 = 3 * 24 * 3600;

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS sub_deliveries(n INTEGER PRIMARY KEY AUTOINCREMENT, sub TEXT NOT NULL,
            ws TEXT NOT NULL, seq INTEGER NOT NULL, via TEXT NOT NULL, at INTEGER NOT NULL, what TEXT NOT NULL,
            ok INTEGER NOT NULL, status TEXT NOT NULL, UNIQUE(sub, seq, via));
        CREATE INDEX IF NOT EXISTS sub_deliveries_sub_ws ON sub_deliveries(sub, ws, via, at);
        CREATE INDEX IF NOT EXISTS sub_deliveries_at ON sub_deliveries(at);",
    )
}

/// Drop delivery rows older than three days.
pub fn purge(c: &Connection, at: i64) -> rusqlite::Result<usize> {
    c.execute("DELETE FROM sub_deliveries WHERE at<?1", [at - KEEP_SECS])
        .inspect_err(|e| tracing::warn!("purge of subscriber deliveries failed: {e}"))
}

/// Forget every delivery row of a removed subscriber.
pub fn forget(c: &Connection, sub: &str) {
    let _ = c.execute("DELETE FROM sub_deliveries WHERE sub=?1", [sub]);
}

/// The status class of one push attempt: never the receiver's own words.
pub fn class(status: Option<u16>, detail: &str) -> &'static str {
    match status {
        Some(s) if (200..300).contains(&s) => "ok",
        Some(s) if (400..500).contains(&s) => "http_4xx",
        Some(s) if (500..600).contains(&s) => "http_5xx",
        Some(_) => "http_other",
        None if detail.starts_with("refused") => "refused",
        None if detail.contains("timed out") || detail.contains("timeout") => "timeout",
        None => "no_answer",
    }
}

/// Note that the event stored at `seq` went to subscriber `sub` by `via` (`push`, or `pull` for `/events` and
/// streams; `ok` false: a push that failed). One row per event and way: a re-read or a retry updates it, so a
/// reader can never push other rows out. The row belongs to the workspace that sent the event (relay-made `ws_`
/// ids only); an event that is gone or not from a workspace, or a subscriber removed meanwhile, leaves no row.
pub fn record(c: &Connection, sub: &str, seq: i64, via: &str, what: &str, ok: bool, status: &str) {
    let ws: Option<String> = c
        .query_row("SELECT from_addr FROM messages WHERE seq=?1", [seq], |r| {
            r.get(0)
        })
        .optional()
        .ok()
        .flatten();
    let Some(ws) = ws.filter(|w| w.starts_with("ws_") && crate::store::ws_exists(c, w)) else {
        return;
    };
    let what: String = what.chars().take(120).collect();
    let _ = c.execute(
        "INSERT INTO sub_deliveries(sub,ws,seq,via,at,what,ok,status)
         SELECT ?1,?2,?3,?4,?5,?6,?7,?8 WHERE EXISTS(SELECT 1 FROM subscribers WHERE id=?1)
         ON CONFLICT(sub,seq,via) DO UPDATE SET at=excluded.at, ok=excluded.ok, status=excluded.status",
        params![sub, ws, seq, via, now(), what, ok, status],
    );
    let _ = c.execute(
        "DELETE FROM sub_deliveries WHERE sub=?1 AND ws=?2 AND via=?3 AND n NOT IN (SELECT n FROM sub_deliveries
         WHERE sub=?1 AND ws=?2 AND via=?3 ORDER BY at DESC, n DESC LIMIT ?4)",
        params![sub, ws, via, KEEP_PER_WS],
    );
}

/// GET /v1/subscribers: the subscribers that listen to the calling workspace (see the module note).
pub async fn list(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let me = auth::workspace(&c, &h)?;
    let since = now() - KEEP_SECS;
    let rows: Vec<(String, Option<String>)> = c
        .prepare("SELECT id, push_url FROM subscribers ORDER BY name COLLATE NOCASE, id")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<Result<_, _>>()?;
    let mut items = Vec::new();
    for (id, push_url) in rows {
        let Some(s) = subs::load(&c, &id)? else {
            continue;
        };
        if !subs::scope(&c, &s).contains(&me) {
            continue;
        }
        let push = push_url.is_some();
        // the way the subscriber gets events now decides which rows count (a pull reader of a push subscriber
        // never hides a failing push)
        let via = if push { "push" } else { "pull" };
        let deliveries: Vec<(i64, String, bool, String)> = c
            .prepare(
                "SELECT at,what,ok,status FROM sub_deliveries WHERE sub=?1 AND ws=?2 AND via=?3 AND at>=?4
                 ORDER BY at DESC, n DESC LIMIT ?5",
            )?
            .query_map(params![s.id, me, via, since, KEEP_PER_WS], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
            })?
            .collect::<Result<_, _>>()?;
        let fails = deliveries.iter().take_while(|d| !d.2).count();
        let last_ok = deliveries.iter().find(|d| d.2).map(|d| fmt_time(d.0));
        let state = match (push, fails) {
            (false, _) => "reading",
            (true, 0) => "ok",
            (true, _) => "failing",
        };
        items.push(json!({
            "id": s.id, "name": s.name, "kinds": kinds_json(&s.kinds),
            "created_at": fmt_time(s.created_at), "mode": if push { "push" } else { "pull" },
            "state": state, "fails_in_a_row": fails, "last_ok_at": last_ok,
            "last_at": deliveries.first().map(|d| fmt_time(d.0)),
            "deliveries": deliveries.iter().map(|d| json!({"at": fmt_time(d.0), "what": d.1, "ok": d.2, "status": d.3})).collect::<Vec<_>>(),
        }));
    }
    Ok(Json(json!({"items": items, "next": null})))
}

fn kinds_json(k: &Kinds) -> Value {
    k.json()
}
