//! One-time connect codes (ORCH-4461, relay-api.md "One-time connect code"): a workspace on another machine joins
//! with a short-lived code instead of copied key files. The admin makes a code for a workspace; the machine that
//! uses it brings an access key it made itself, so no secret travels back and a lost answer can be asked for again
//! with the same code and key. Using a code does what "Replace access key" does: the old access key stops and the
//! stored signing key is dropped, so the new machine registers its own.
use crate::error::*;
use crate::state::AppState;
use crate::util::*;
use axum::body::Bytes;
use axum::extract::{ConnectInfo, Path, State};
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use std::net::SocketAddr;

pub const PREFIX: &str = "orcc_";
/// How long a code can be used.
pub const CODE_SECS: i64 = 3600;

const ENDED: &str =
    "This connect code was already used, was replaced or has run out. Ask your relay admin for a new one.";

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    // one open code per workspace; `used_hash`: the hash of the access key that used it (for a repeated call)
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS connect_codes(workspace TEXT PRIMARY KEY, hash TEXT NOT NULL UNIQUE,
            expires_at INTEGER NOT NULL, moves INTEGER NOT NULL DEFAULT 0, used_hash TEXT);",
    )
}

/// A new access key for a workspace: the old one stops, the signing key and a key change waiting for approval
/// belonged to it and go, and so does an open connect code. False: no such workspace.
pub fn relink(c: &Connection, id: &str, new_hash: &str) -> rusqlite::Result<bool> {
    let n = c.execute(
        "UPDATE workspaces SET token_hash=?2, unlinked_at=NULL, unlinked_hash=NULL, idle_warned_at=NULL, linked_at=?3,
           pending_description=NULL, pending_tags=NULL, pending_at=NULL, pending_rev=NULL,
           sign_key=NULL, sign_key_at=NULL WHERE id=?1",
        params![id, new_hash, now()],
    )?;
    c.execute("DELETE FROM sign_key_change WHERE ws=?1", [id])?;
    c.execute("DELETE FROM connect_codes WHERE workspace=?1", [id])?;
    // a workspace linked again gets no shared MCP server by itself (contracts/mcp-shared.md section 9)
    crate::mcpshared::forget_ws(c, id)?;
    Ok(n > 0)
}

/// A computer uses this workspace: it called the relay or registered a key, and was not unlinked since.
const CONNECTED: &str =
    "w.unlinked_at IS NULL AND (w.last_seen IS NOT NULL OR w.sign_key IS NOT NULL)";

fn private(status: StatusCode, v: Value) -> Response {
    (status, [(header::CACHE_CONTROL, "no-store")], Json(v)).into_response()
}

/// `POST /admin/api/workspaces/<id>/connect-code` `{move?: bool}`: a code, shown once. It changes nothing until it
/// is used. A workspace that is connected somewhere needs `move: true`, because using the code disconnects it there.
pub async fn admin_make(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Res<Response> {
    crate::auth::admin(&app, &h)?;
    let v = crate::api::parse_body(&body)?;
    let moving = match v.get("move") {
        None => false,
        Some(Value::Bool(b)) => *b,
        _ => return Err(invalid("`move` must be true or false.")),
    };
    let mut db = app.db.lock().unwrap();
    let c = db.transaction()?;
    let row: Option<(String, bool)> = c
        .query_row(
            &format!("SELECT w.name, {CONNECTED} FROM workspaces w WHERE w.id=?1"),
            [&id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let Some((name, connected)) = row else {
        return Err(not_found("No such workspace."));
    };
    if connected && !moving {
        return Err(conflict(
            "This workspace is connected on a computer already. Say that you move it: that computer is disconnected when the code is used.",
        ));
    }
    let code = rand_token(PREFIX, 32);
    let expires = now() + CODE_SECS;
    c.execute(
        "INSERT OR REPLACE INTO connect_codes(workspace,hash,expires_at,moves) VALUES(?1,?2,?3,?4)",
        params![id, token_hash(&code), expires, moving],
    )?;
    crate::webapp::history(
        &c,
        "connect_code",
        &name,
        "a one-time connect code was made",
    );
    c.commit()?;
    Ok(private(
        StatusCode::CREATED,
        json!({"id": id, "name": name, "code": code, "expires": fmt_time(expires),
            "url": app.cfg.public_url.trim_end_matches('/')}),
    ))
}

/// An access key as this relay hands them out: `orn_` and 32 bytes in base64url.
fn token_ok(t: &str) -> bool {
    t.strip_prefix("orn_").is_some_and(|k| {
        k.len() == 43
            && k.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
    })
}

/// `POST /v1/connect` `{code, token}` (no other sign-in): the machine becomes the workspace of the code, with the
/// access key it made. The same code with the same key again answers the same until the code's hour is over.
pub async fn redeem(
    State(app): State<AppState>,
    peer: Option<ConnectInfo<SocketAddr>>,
    h: HeaderMap,
    body: Bytes,
) -> Res<Response> {
    let v = crate::api::parse_body(&body)?;
    let code = v["code"]
        .as_str()
        .filter(|c| c.starts_with(PREFIX))
        .ok_or_else(|| invalid("`code` is the one-time connect code from your admin (orcc_…)."))?;
    let token = v["token"]
        .as_str()
        .filter(|t| token_ok(t))
        .ok_or_else(|| invalid("`token` must be orn_ and 43 base64url characters."))?;
    let new_hash = token_hash(token);
    let mut db = app.db.lock().unwrap();
    let c = db.transaction()?;
    type Row = (String, String, Option<String>, String, bool);
    let row: Option<Row> = c
        .query_row(
            &format!(
                "SELECT w.id, w.name, k.used_hash, w.token_hash, {CONNECTED} AND k.moves=0
                 FROM connect_codes k JOIN workspaces w ON w.id=k.workspace WHERE k.hash=?1 AND k.expires_at>=?2"
            ),
            params![token_hash(code), now()],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
        )
        .optional()?;
    let Some((id, name, used, current, taken)) = row else {
        return Err(gone(ENDED));
    };
    match used {
        // the answer was lost on the way: nothing changes, the key already is this workspace's
        Some(u) if ct_eq(&u, &new_hash) && ct_eq(&current, &new_hash) => {}
        Some(_) => return Err(gone(ENDED)),
        // connected somewhere else since the code was made, and nobody said it moves
        None if taken => return Err(gone(ENDED)),
        None => {
            let (hash, expires): (String, i64) = c.query_row(
                "SELECT hash, expires_at FROM connect_codes WHERE workspace=?1",
                [&id],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )?;
            relink(&c, &id, &new_hash)?;
            c.execute(
                "INSERT INTO connect_codes(workspace,hash,expires_at,used_hash) VALUES(?1,?2,?3,?4)",
                params![id, hash, expires, new_hash],
            )?;
            let from = crate::signin_pages::client_addr(peer.map(|p| p.0), &h);
            crate::webapp::history(
                &c,
                "connect_code",
                &name,
                &format!("connected with a one-time code from {from}"),
            );
        }
    }
    c.commit()?;
    crate::mcpcall::look_again(&app, &db);
    Ok(private(
        StatusCode::OK,
        json!({"workspace": id, "name": name}),
    ))
}
