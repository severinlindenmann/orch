//! One list of a person's workspaces (ORCH-4249, draft B of ORCH-4247; contracts/relay-signin.md `places`):
//! every workspace the person has a right on, with its name, icon, colour, dashboard address and whether it was
//! heard from lately. Used by
//! - the web app's home "Your workspaces" (`GET /app/places`, the person's own browser: also pins and the local
//!   dashboard port, `local_port`, which a workspace sends in `X-Orch-Local-Port`; both only for a workspace the
//!   web app may open for this person, ORCH-4842),
//! - the dashboards' switcher (`POST /v1/signin/places`, workspace auth): only for a live sign-in of that person
//!   on the asking workspace, named by the hand-over id the exchange gave (`handover`). Never pins, ports or the
//!   rights of others: a workspace learns names and dashboard addresses of the other workspaces of a person who is
//!   signed in to it right now, and nothing else.
//! - Hide (ORCH-4525): a person hides a workspace from their own list; every list then says `hidden: true` for it.
//!   Only the display: rights, sign-in, chats and notifications never look at it. Set by the person's browser
//!   (`POST /app/places/hidden`), a dashboard they are signed in to (`POST /v1/signin/places/hidden`, the same
//!   live hand-over as the list) and their phone (`PATCH /v1/phone/workspaces/<ws>` `hidden`).
//! - `GET /login`: the web app (`/app`), whose home is that list.
use crate::api::parse_body;
use crate::error::*;
use crate::state::AppState;
use crate::util::*;
use axum::body::Bytes;
use axum::extract::State;
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};

/// A hand-over id works this long after the sign-in: the longest a dashboard session lives while it is used
/// (`CAP_DAYS` in workspace/src/orch/dashlogin.py; keep both the same, ORCH-5435).
pub const HANDOVER_SECS: i64 = 180 * 86400;
/// The local port a workspace may send (`X-Orch-Local-Port`).
pub const PORT_MIN: i64 = 1024;
pub const PORT_MAX: i64 = 65535;
/// Most rows in one list.
pub const MAX_ITEMS: usize = 200;
/// Live hand-overs per person and workspace (one per sign-in; the oldest go first).
pub const MAX_HANDOVERS: i64 = 10;

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    let _ = c.execute("ALTER TABLE workspaces ADD COLUMN local_port INTEGER", []);
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS signin_handovers (
            hash TEXT PRIMARY KEY,
            workspace TEXT NOT NULL,
            person TEXT NOT NULL,
            gen INTEGER NOT NULL,
            created_at INTEGER NOT NULL
         );
         CREATE INDEX IF NOT EXISTS signin_handovers_person ON signin_handovers(person);
         CREATE TABLE IF NOT EXISTS person_hidden (
            person TEXT NOT NULL,
            workspace TEXT NOT NULL,
            PRIMARY KEY(person, workspace)
         );",
    )
}

/// Drop hand-overs past their time.
pub fn purge(c: &Connection, at: i64) {
    let _ = c.execute(
        "DELETE FROM signin_handovers WHERE created_at < ?1",
        [at - HANDOVER_SECS],
    );
}

/// A new hand-over id for a sign-in of `person` (at generation `gen`) on `ws`; only its hash is kept.
pub fn new_handover(c: &Connection, ws: &str, person: &str, gen: i64) -> rusqlite::Result<String> {
    let id = rand_token("sh_", 32);
    c.execute(
        "INSERT INTO signin_handovers(hash,workspace,person,gen,created_at) VALUES(?1,?2,?3,?4,?5)",
        params![token_hash(&id), ws, person, gen, now()],
    )?;
    c.execute(
        "DELETE FROM signin_handovers WHERE workspace=?1 AND person=?2 AND hash NOT IN
           (SELECT hash FROM signin_handovers WHERE workspace=?1 AND person=?2
            ORDER BY created_at DESC, rowid DESC LIMIT ?3)",
        params![ws, person, MAX_HANDOVERS],
    )?;
    Ok(id)
}

/// Every hand-over of a person ends (admin Reset, removal).
pub fn end_handovers(c: &Connection, person: &str) {
    let _ = c.execute("DELETE FROM signin_handovers WHERE person=?1", [person]);
}

/// The workspaces this person hid from their list.
pub fn hidden_of(c: &Connection, person: &str) -> rusqlite::Result<Vec<String>> {
    c.prepare("SELECT workspace FROM person_hidden WHERE person=?1")?
        .query_map([person], |r| r.get(0))?
        .collect()
}

/// Hide or show `ws` in the person's own lists. `false` (nothing changed) when they have no right on it.
pub fn set_hidden(c: &Connection, person: &str, ws: &str, hidden: bool) -> rusqlite::Result<bool> {
    if crate::signin::right_of(c, person, ws)?.is_none() {
        return Ok(false);
    }
    c.execute(
        if hidden {
            "INSERT OR IGNORE INTO person_hidden(person,workspace) VALUES(?1,?2)"
        } else {
            "DELETE FROM person_hidden WHERE person=?1 AND workspace=?2"
        },
        [person, ws],
    )?;
    Ok(true)
}

/// Drop the marks of rights the person no longer has (after their rights changed): a right given again later starts
/// as shown, one that stayed keeps its mark.
pub fn tidy_hidden(c: &Connection, person: &str) -> rusqlite::Result<()> {
    c.execute(
        "DELETE FROM person_hidden WHERE person=?1 AND workspace NOT IN
           (SELECT workspace FROM person_rights WHERE person=?1)",
        [person],
    )?;
    Ok(())
}

/// The local dashboard port of `X-Orch-Local-Port`, when it is a plain number in range. Anything else: none.
pub fn local_port(h: &HeaderMap) -> Option<i64> {
    let v = h.get("x-orch-local-port")?.to_str().ok()?.trim();
    if v.is_empty() || v.len() > 5 || !v.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let p: i64 = v.parse().ok()?;
    (PORT_MIN..=PORT_MAX).contains(&p).then_some(p)
}

/// The person's workspaces (a right on each), sorted by name: `{id, name, icon, color, dashboard_url, online,
/// last_seen, web_app, hidden}` plus, with `own` (the device id of the person's own browser), `local_port` (only while
/// online) and `pins`, both only for a workspace that browser reaches.
pub fn places_of(
    c: &Connection,
    key: &crate::crypto::Key,
    person: &str,
    own: Option<&str>,
) -> rusqlite::Result<Vec<Value>> {
    // pins and the port only for what this browser reaches (ORCH-4842): `[]` and `null` where the web app is off or
    // vetoed, while the person's "Phones and browsers" is off, or where the workspace and this browser parted
    let reach = match own {
        Some(dev) => crate::webapp::reach_of(c, dev)?.unwrap_or_default(),
        None => vec![],
    };
    let mut st = c.prepare(
        "SELECT w.id, w.name, w.last_seen, w.dashboard_url, w.local_port,
                COALESCE(w.web_app=1 AND w.web_app_veto=0, 0), h.person IS NOT NULL
         FROM person_rights r JOIN workspaces w ON w.id=r.workspace
         LEFT JOIN person_hidden h ON h.person=r.person AND h.workspace=r.workspace
         WHERE r.person=?1 ORDER BY w.name COLLATE NOCASE, w.id LIMIT ?2",
    )?;
    type Row = (
        String,
        String,
        Option<i64>,
        Option<String>,
        Option<i64>,
        bool,
        bool,
    );
    let rows: Vec<Row> = st
        .query_map(params![person, MAX_ITEMS as i64], |r| {
            Ok((
                r.get(0)?,
                r.get(1)?,
                r.get(2)?,
                r.get(3)?,
                r.get(4)?,
                r.get(5)?,
                r.get(6)?,
            ))
        })?
        .collect::<Result<_, _>>()?;
    let mut out = Vec::with_capacity(rows.len());
    for (id, name, last, dash, port, web_app, hidden) in rows {
        let online = crate::store::online(last);
        let mut item = json!({"id": id, "name": name, "dashboard_url": dash, "online": online,
            "last_seen": last.map(fmt_time), "web_app": web_app, "hidden": hidden});
        crate::look::add_to(c, &mut item, false);
        if own.is_some() {
            item["local_port"] = Value::Null;
            item["pins"] = json!([]);
            if reach.contains(&id) {
                if online {
                    item["local_port"] = port.into();
                }
                crate::pins::add_to_phone_card(c, key, &mut item);
                // add_to_phone_card wrote dashboard_url again from the same column: same value
            }
        }
        out.push(item);
    }
    Ok(out)
}

/// The person and generation of a live hand-over of `ws`, or `None` (unknown, other workspace, too old, person
/// gone, reset since, no right here any more).
fn live_handover(c: &Connection, ws: &str, id: &str) -> rusqlite::Result<Option<String>> {
    let row: Option<(String, String, i64, i64)> = c
        .query_row(
            "SELECT workspace, person, gen, created_at FROM signin_handovers WHERE hash=?1",
            [token_hash(id)],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
        )
        .optional()?;
    let Some((hws, person, gen, at)) = row else {
        return Ok(None);
    };
    if !ct_eq(&hws, ws) || now() - at >= HANDOVER_SECS {
        return Ok(None);
    }
    let cur: Option<i64> = c
        .query_row("SELECT gen FROM people WHERE id=?1", [&person], |r| {
            r.get(0)
        })
        .optional()?;
    if cur != Some(gen) || crate::signin::right_of(c, &person, ws)?.is_none() {
        return Ok(None);
    }
    Ok(Some(person))
}

fn handover_ended() -> ApiError {
    forbidden_code(
        "handover_ended",
        "This sign-in has ended at the relay. Drop the list of workspaces.",
    )
}

/// The person of the `handover` in a workspace's call, or the refusal.
fn person_of_handover(c: &Connection, ws: &str, v: &Value) -> Res<String> {
    let Some(id) = v["handover"]
        .as_str()
        .filter(|s| s.len() <= 100 && s.starts_with("sh_"))
    else {
        return Err(invalid(
            "`handover` must be the hand-over id of a sign-in (sh_…).",
        ));
    };
    live_handover(c, ws, id)?.ok_or_else(handover_ended)
}

/// Set `{workspace, hidden}` of a body for `person`; the answer is `{id, hidden}`. A workspace the person has no
/// right on and one that does not exist answer the same.
fn hide_from_body(c: &Connection, person: &str, v: &Value) -> Res<Json<Value>> {
    let Some(ws) = v["workspace"].as_str().filter(|s| s.len() <= 64) else {
        return Err(invalid("`workspace` must be a workspace id (ws_…)."));
    };
    let Some(hidden) = v["hidden"].as_bool() else {
        return Err(invalid("`hidden` must be true or false."));
    };
    if !set_hidden(c, person, ws, hidden)? {
        return Err(not_found("No such workspace."));
    }
    Ok(Json(json!({"id": ws, "hidden": hidden})))
}

/// `POST /v1/signin/places/hidden {handover, workspace, hidden}`: Hide and Show in a dashboard's switcher
/// (workspace auth and the person's live sign-in there). `workspace` may be any of the person's own.
pub async fn workspace_hide(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let ws = crate::auth::workspace(&c, &h)?;
    let v = parse_body(&body)?;
    let person = person_of_handover(&c, &ws, &v)?;
    hide_from_body(&c, &person, &v)
}

/// `POST /v1/signin/places {handover}`: the list for a dashboard's switcher (workspace auth).
pub async fn workspace_places(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let ws = crate::auth::workspace(&c, &h)?;
    let v = parse_body(&body)?;
    let person = person_of_handover(&c, &ws, &v)?;
    let items: Vec<Value> = places_of(&c, &app.key, &person, None)?
        .into_iter()
        .map(|mut it| {
            it["current"] = (it["id"].as_str() == Some(ws.as_str())).into();
            it
        })
        .collect();
    Ok(Json(json!({ "items": items })))
}

/// The person and device id of the browser session the web app's session layer vouched for.
fn web_person(c: &Connection, h: &HeaderMap) -> Res<(String, String)> {
    let dev = crate::webapp::vouched_device(h).ok_or_else(unauthorized)?;
    let person: Option<String> = c
        .query_row(
            "SELECT person_id FROM phones WHERE id=?1 AND kind='web'",
            [&dev],
            |r| r.get(0),
        )
        .optional()?
        .flatten();
    Ok((person.ok_or_else(unauthorized)?, dev))
}

/// `POST /app/places/hidden {workspace, hidden}`: Hide and Show on "Your workspaces" (the session layer checked the
/// browser and the session).
pub async fn app_hide(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let (person, _) = web_person(&c, &h)?;
    hide_from_body(&c, &person, &parse_body(&body)?)
}

/// `GET /app/places`: the web app's home "Your workspaces" (the signed-in person's own browser).
pub async fn app_places(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let (person, dev) = web_person(&c, &h)?;
    let items = places_of(&c, &app.key, &person, Some(&dev))?;
    Ok(Json(json!({ "items": items })))
}

/// The web app routes of this file (they sit behind the web app's session layer).
pub fn app_router() -> Router<AppState> {
    Router::new()
        .route("/app/places", get(app_places))
        .route("/app/places/hidden", post(app_hide))
}

/// `GET /login` and the bare address `GET /`: the web app, whose home is "Your workspaces".
pub async fn login() -> Response {
    (
        StatusCode::SEE_OTHER,
        [
            (header::LOCATION, "/app#start"),
            (header::CACHE_CONTROL, "no-store"),
        ],
    )
        .into_response()
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::HeaderValue;

    #[test]
    fn local_port_takes_only_plain_numbers_in_range() {
        let mut h = HeaderMap::new();
        for (v, want) in [
            ("64381", Some(64381)),
            (" 8080 ", Some(8080)),
            ("1024", Some(1024)),
            ("65535", Some(65535)),
            ("1023", None),
            ("65536", None),
            ("0", None),
            ("-1", None),
            ("80a", None),
            ("123456", None),
            ("", None),
        ] {
            h.insert("x-orch-local-port", HeaderValue::from_str(v).unwrap());
            assert_eq!(local_port(&h), want, "{v:?}");
        }
        h.remove("x-orch-local-port");
        assert_eq!(local_port(&h), None);
    }
}
