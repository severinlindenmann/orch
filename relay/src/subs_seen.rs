//! What a workspace may see of the subscribers that listen to it (relay-api.md "Subscribers seen by a
//! workspace", ORCH-4577): `GET /v1/subscribers`, read-only, workspace auth.
//!
//! Only subscribers whose current scope holds the calling workspace are listed, and of each only its name, what it
//! receives, how it gets it (push or pull) and the deliveries of THIS workspace's events. Never the token, the push
//! address or secret, the subscriber's workspace and group lists, its rights or anything of another workspace's
//! events. The state, the last good delivery and the failures in a row are worked out from this workspace's own
//! delivery rows only, so they say nothing about traffic of other workspaces. `stopped` is true only for the workspace
//! whose own event the relay gave up on; the others are not told (ORCH-5426). A delivery's result is a status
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
    )?;
    // ORCH-5426: `fails` = failed tries of this event since it last went through; `stopped` = the relay gave up on it.
    let has: bool = c.query_row(
        "SELECT COUNT(*) FROM pragma_table_info('sub_deliveries') WHERE name='fails'",
        [],
        |r| r.get::<_, i64>(0).map(|n| n > 0),
    )?;
    if !has {
        // A receiver that is failing right now keeps its count: its newest push row is the event being tried.
        c.execute_batch(
            "BEGIN;
            ALTER TABLE sub_deliveries ADD COLUMN stopped INTEGER NOT NULL DEFAULT 0;
            ALTER TABLE sub_deliveries ADD COLUMN fails INTEGER NOT NULL DEFAULT 0;
            UPDATE sub_deliveries SET fails=1 WHERE ok=0;
            UPDATE sub_deliveries SET
                fails=(SELECT MAX(s.push_fails,1) FROM subscribers s WHERE s.id=sub),
                stopped=(SELECT COALESCE(s.push_state,'')='failing' FROM subscribers s WHERE s.id=sub)
              WHERE ok=0 AND via='push' AND sub IN (SELECT id FROM subscribers)
                AND n=(SELECT d.n FROM sub_deliveries d WHERE d.sub=sub_deliveries.sub AND d.via='push'
                       ORDER BY d.at DESC, d.n DESC LIMIT 1);
            COMMIT;",
        )?;
    }
    Ok(())
}

/// Drop delivery rows older than three days, but keep the one a receiver is stopped on: nothing tries it again, and
/// without it the receiver would look fine.
pub fn purge(c: &Connection, at: i64) -> rusqlite::Result<usize> {
    c.execute(
        "DELETE FROM sub_deliveries WHERE at<?1 AND NOT (stopped=1
            AND sub IN (SELECT id FROM subscribers WHERE push_state='failing'))",
        [at - KEEP_SECS],
    )
    .inspect_err(|e| tracing::warn!("purge of subscriber deliveries failed: {e}"))
}

/// Forget every delivery row of a removed subscriber.
pub fn forget(c: &Connection, sub: &str) {
    let _ = c.execute("DELETE FROM sub_deliveries WHERE sub=?1", [sub]);
}

/// The relay gave up on the event at `seq`: at most one row per subscriber says so.
pub fn stop(c: &Connection, sub: &str, seq: i64) {
    let _ = c.execute(
        "UPDATE sub_deliveries SET stopped=(seq=?2) WHERE sub=?1 AND via='push'",
        params![sub, seq],
    );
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
/// streams; `ok` false: a push that failed). One row per event and way: a re-read or a retry updates it (and
/// counts the failed tries), so a reader can never push other rows out. The row belongs to the workspace that sent
/// the event (relay-made `ws_` ids only); an event that is gone or not from a workspace, or a subscriber removed
/// meanwhile, leaves no row.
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
        "INSERT INTO sub_deliveries(sub,ws,seq,via,at,what,ok,status,fails)
         SELECT ?1,?2,?3,?4,?5,?6,?7,?8,1-?7 WHERE EXISTS(SELECT 1 FROM subscribers WHERE id=?1)
         ON CONFLICT(sub,seq,via) DO UPDATE SET at=excluded.at, ok=excluded.ok, status=excluded.status,
            fails=CASE WHEN excluded.ok THEN 0 ELSE sub_deliveries.fails+1 END",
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
    let rows: Vec<(String, Option<String>, bool)> = c
        .prepare("SELECT id, push_url, COALESCE(push_state,'')='failing' FROM subscribers ORDER BY name COLLATE NOCASE, id")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
        .collect::<Result<_, _>>()?;
    let mut items = Vec::new();
    for (id, push_url, gave_up) in rows {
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
        let deliveries: Vec<(i64, String, bool, String, i64, bool)> = c
            .prepare(
                "SELECT at,what,ok,status,fails,stopped AND ?6 FROM sub_deliveries
                 WHERE sub=?1 AND ws=?2 AND via=?3 AND (at>=?4 OR (stopped AND ?6)) ORDER BY at DESC, n DESC LIMIT ?5",
            )?
            .query_map(params![s.id, me, via, since, KEEP_PER_WS, gave_up], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?))
            })?
            .collect::<Result<_, _>>()?;
        // one row per event, so the tries are counted on the rows
        let fails: i64 = deliveries.iter().take_while(|d| !d.2).map(|d| d.4).sum();
        let stopped = push && deliveries.iter().any(|d| d.5);
        let last_ok = deliveries.iter().find(|d| d.2).map(|d| fmt_time(d.0));
        let state = match (push, fails) {
            (false, _) => "reading",
            (true, 0) => "ok",
            (true, _) => "failing",
        };
        items.push(json!({
            "id": s.id, "name": s.name, "kinds": kinds_json(&s.kinds),
            "created_at": fmt_time(s.created_at), "mode": if push { "push" } else { "pull" },
            "state": state, "fails_in_a_row": fails, "stopped": stopped, "last_ok_at": last_ok,
            "last_at": deliveries.first().map(|d| fmt_time(d.0)),
            "deliveries": deliveries.iter().map(|d| json!({"at": fmt_time(d.0), "what": d.1, "ok": d.2, "status": d.3})).collect::<Vec<_>>(),
        }));
    }
    Ok(Json(json!({"items": items, "next": null})))
}

fn kinds_json(k: &Kinds) -> Value {
    k.json()
}
