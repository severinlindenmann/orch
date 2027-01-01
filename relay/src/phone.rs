//! Phone API (`/v1/phone/*`) and push for new questions.
use crate::api::parse_body;
use crate::auth;
use crate::error::*;
use crate::packed::{packed, Packed};
use crate::state::AppState;
use crate::store::{self, msg_from_row, MSG_COLS};
use crate::util::*;
use axum::body::Bytes;
use axum::extract::{DefaultBodyLimit, Query, State};
use axum::http::{HeaderMap, StatusCode};
use axum::routing::{get, patch, post};
use axum::{Json, Router};
use rusqlite::{params, OptionalExtension};
use serde_json::{json, Value};
use std::collections::HashMap;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/v1/phone/pair", post(pair))
        .route(
            "/v1/phone/push",
            post(register_push).delete(crate::webapp::push_off),
        )
        .route("/v1/phone/workspaces", get(workspaces))
        .route(
            "/v1/phone/workspaces/:id",
            patch(patch_workspace).delete(delete_workspace),
        )
        .route("/v1/phone/groups/:host/:id", patch(patch_group))
        .route(
            "/v1/phone/tickets/:ws/:ticket",
            patch(crate::news::patch_ticket),
        )
        .route("/v1/phone/questions", get(questions))
        .route("/v1/phone/answer", post(answer))
        .route("/v1/phone/send", post(send))
        .route("/v1/phone/control", post(mobile_gone))
        .route(
            "/v1/phone/messages",
            get(messages).post(crate::msgv2_api::phone_send),
        )
        .route("/v1/phone/items", get(items))
        .route("/v1/phone/updates", get(updates))
        .route(
            "/v1/phone/blobs",
            post(upload_blob).layer(DefaultBodyLimit::disable()),
        )
        .route("/v1/phone/blobs/:id", get(blob))
        .route("/v1/phone/speech/:id", get(speech))
        .route(
            "/v1/phone/settings",
            get(get_settings).patch(patch_settings),
        )
        .route("/v1/phone/invitations/redeem", post(redeem))
        // Lane R2 (speech, transcribe) adds its routes below this line.
        .route("/v1/phone/signout", post(signout))
        .route(
            "/v1/phone/transcribe",
            post(crate::transcribe::phone)
                .layer(DefaultBodyLimit::max(crate::transcribe::MAX_AUDIO + 1024)),
        )
}

/// The device API is used by the phone app (no `Origin` header) and by the relay's own browser page (ORCH-1197).
/// A request a web page on any other site makes is refused before it reaches a handler: it cannot use up or
/// redeem an invitation, and a device token sent from there does nothing. No CORS headers are ever sent.
pub async fn same_origin_only(
    State(app): State<AppState>,
    req: axum::extract::Request,
    next: axum::middleware::Next,
) -> axum::response::Response {
    use axum::response::IntoResponse;
    if let Some(o) = req.headers().get(axum::http::header::ORIGIN) {
        let own = app.cfg.public_url.trim_end_matches('/');
        let ok = o
            .to_str()
            .is_ok_and(|o| o.trim_end_matches('/').eq_ignore_ascii_case(own));
        if !ok {
            return forbidden("Use this from the orch app or from this relay's own page.")
                .into_response();
        }
    }
    next.run(req).await
}

async fn mobile_gone(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    auth::phone(&app.db.lock().unwrap(), &h)?;
    Err(crate::api::mobile_gone())
}

async fn pair(State(app): State<AppState>, body: Bytes) -> Res<(StatusCode, Json<Value>)> {
    let v = parse_body(&body)?;
    let code = v["code"].as_str().unwrap_or("");
    // The phone's own public key (ORCH-1204); a bad key refuses the pairing before the code is used.
    let phone_key = crate::phonekeys::from_pair_request(&v)?;
    // What the phone reads (message-standard.md §7.2); a bad value refuses the pairing before the code is used.
    let caps = v.get("msg").map(crate::msgv2::parse_caps).transpose()?;
    let mut c = app.db.lock().unwrap();
    let row: Option<(String, i64, bool)> = c
        .query_row(
            "SELECT phone_id,expires_at,used FROM pair_codes WHERE hash=?1",
            [token_hash(code)],
            |r| Ok((r.get(0)?, r.get(1)?, r.get::<_, i64>(2)? != 0)),
        )
        .optional()?;
    let Some((pid, exp, used)) = row else {
        return Err(unknown_pair_code());
    };
    if used || exp < now() {
        return Err(gone("This pairing code was already used or has expired."));
    }
    // ORCH-4140: browsers sign in with the person's relay account; a browser link not used yet no longer works
    let kind: String = c.query_row("SELECT kind FROM phones WHERE id=?1", [&pid], |r| r.get(0))?;
    if kind != "phone" {
        return Err(gone(
            "Browser links are no longer used. Sign in with your relay account on this relay's /app page.",
        ));
    }
    // ORCH-4504: a phone always belongs to a person; a code made before that (no person) is not used any more
    let has_person: bool = c.query_row(
        "SELECT person_id IS NOT NULL FROM phones WHERE id=?1",
        [&pid],
        |r| r.get(0),
    )?;
    if !has_person {
        return Err(gone(OLD_PHONE_CODE));
    }
    let token = rand_token("orn_", 32);
    let tx = c.transaction()?;
    tx.execute(
        "UPDATE pair_codes SET used=1 WHERE hash=?1",
        [token_hash(code)],
    )?;
    tx.execute(
        "UPDATE phones SET token_hash=?2, last_seen=?3, paired_at=?3 WHERE id=?1",
        params![pid, token_hash(&token), now()],
    )?;
    crate::webapp::remember_device(&tx, &pid)?;
    // A phone names itself; a browser keeps the name the admin gave it (the owner ties devices by that name).
    if let Some(n) = v["name"].as_str().and_then(store::clean_phone_name) {
        tx.execute(
            "UPDATE phones SET name=?2 WHERE id=?1 AND kind='phone'",
            params![pid, n],
        )?;
    }
    // Phones and browsers alike (message-standard.md §12.5, D4): the key comes only with a pairing; the browser
    // makes it with WebCrypto and signs its answers, decisions and read marks like a phone.
    crate::phonekeys::set_on_pair(&tx, &pid, phone_key.as_deref())?;
    // a new sign-in that says nothing reads v1 only, whatever an earlier sign-in of this entry said
    match &caps {
        Some(caps) => crate::msgv2::set_caps(&tx, &pid, caps)?,
        None => crate::msgv2::clear_caps(&tx, &pid)?,
    }
    // ORCH-3731: the reply is built inside the same transaction; an error before the commit leaves the code
    // unused, and nothing can fail after it (the phone always gets the token of a spent code).
    let (list, dev_name): (String, String) = tx.query_row(
        "SELECT workspaces,name FROM phones WHERE id=?1",
        [&pid],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    // Its workspaces now list this phone (refresh) and may send to it.
    store::bump_and_hint(&tx, &app.key, &store::parse_ws_list(&list))?;
    let ws: Vec<Value> = store::parse_ws_list(&list)
        .iter()
        .filter_map(|w| store::ws_name(&tx, w).map(|n| json!({"id": w, "name": n})))
        .collect();
    let reply = json!({"phone_id": pid, "token": token, "name": dev_name, "workspaces": ws,
        "msg": crate::msgv2::caps_or_v1(&tx, &pid)});
    tx.commit()?;
    // its workspaces hear the hint at once, not when their inbox long poll runs out
    app.notify.notify_waiters();
    Ok((StatusCode::CREATED, Json(reply)))
}

async fn register_push(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<StatusCode> {
    let v = parse_body(&body)?;
    // a browser of the web app: its Web Push address (ORCH-4142)
    if v.get("webpush").is_some() {
        return crate::webapp::push_on(&app, &h, &v["webpush"]);
    }
    let t = v["apns_token"].as_str().unwrap_or("");
    if !(64..=200).contains(&t.len()) || !t.bytes().all(|c| c.is_ascii_hexdigit()) {
        return Err(invalid(
            "`apns_token` must be a hex string of 64 to 200 characters.",
        ));
    }
    let c = app.db.lock().unwrap();
    let (pid, ..) = auth::phone(&c, &h)?;
    // an address belongs to one install of the app: an older entry that still holds it (the app was paired again
    // with a new code) gives it up, or one message is two notifications on the same phone
    c.execute(
        "UPDATE phones SET apns_token=NULL WHERE apns_token=?2 AND id<>?1",
        params![pid, t],
    )?;
    c.execute(
        "UPDATE phones SET apns_token=?2, sandbox=?3 WHERE id=?1",
        params![pid, t, v["sandbox"].as_bool().unwrap_or(false)],
    )?;
    Ok(StatusCode::NO_CONTENT)
}

/// Open questions for phone `pid`: sent to `phones` or to this phone, by a workspace on its list.
fn open_questions(
    c: &rusqlite::Connection,
    pid: &str,
    ws: &[String],
) -> rusqlite::Result<Vec<store::Msg>> {
    let list = serde_json::to_string(ws).unwrap_or("[]".into());
    let mut st = c.prepare(OPEN_QUESTIONS_SQL)?;
    let rows = st
        .query_map(params![pid, list], msg_from_row)?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(rows)
}

/// Open questions to `phones` or to one phone (?1) from the workspaces in the JSON list (?2). One index-driven
/// branch per case, joined from `json_each`: no scan of the whole messages table.
pub const OPEN_QUESTIONS_SQL: &str = "SELECT seq,id,from_addr,to_addr,type,created_at,ticket,reply_to,payload,acked_at FROM (
        SELECT m.* FROM json_each(?2) j CROSS JOIN messages m
          WHERE m.type='question' AND m.to_addr='phones' AND m.from_addr=j.value
        UNION ALL
        SELECT m.* FROM json_each(?2) j CROSS JOIN messages m
          WHERE m.type='question' AND m.to_addr=?1 AND m.from_addr=j.value
     ) m WHERE NOT EXISTS (SELECT 1 FROM messages a WHERE a.reply_to=m.id AND a.type='answer')
       AND NOT EXISTS (SELECT 1 FROM question_taken_back t WHERE t.question_id=m.id) ORDER BY seq DESC";

/// Texts for a phone: ?1 phone id, ?2 cursor, ?3 JSON workspace list, ?4 paired-at, ?5 limit.
pub const MESSAGES_SQL: &str = "SELECT seq,id,from_addr,to_addr,type,created_at,ticket,reply_to,payload,acked_at FROM (
        SELECT m.* FROM json_each(?3) j CROSS JOIN messages m
          WHERE m.type='text' AND m.to_addr='phones' AND m.from_addr=j.value AND m.stored_at>=?4 AND m.seq<?2
        UNION ALL
        SELECT m.* FROM json_each(?3) j CROSS JOIN json_each(?1) d CROSS JOIN messages m
          WHERE m.type='text' AND m.to_addr=d.value AND m.from_addr=j.value AND m.seq<?2
        UNION ALL
        SELECT m.* FROM json_each(?3) j CROSS JOIN json_each(?1) d CROSS JOIN messages m
          WHERE m.type='text' AND m.from_addr=d.value AND m.to_addr=j.value AND m.seq<?2
     ) ORDER BY seq DESC LIMIT ?5";

/// One ticket's texts (ORCH-6290), newest first, seen by the same rules as `MESSAGES_SQL` (?1 JSON list of device ids,
/// ?2 seq cursor, ?3 the workspace, ?4 paired-at, ?5 batch size, ?6 ticket). `starts` are the texts the workspace
/// answered on this ticket: the phone's own text that began it carries no ticket, nor does an extra take sent after it.
pub const TICKET_MESSAGES_SQL: &str = "WITH
    own(id) AS (SELECT value FROM json_each(?1)),
    starts(id) AS (SELECT m.reply_to FROM messages m
        WHERE m.ticket=?6 AND m.type='text' AND m.from_addr=?3 AND m.reply_to IS NOT NULL)
    SELECT seq,id,from_addr,to_addr,type,created_at,ticket,reply_to,payload,acked_at FROM messages WHERE seq IN (
        SELECT m.seq FROM messages m WHERE m.ticket=?6 AND m.type='text' AND m.seq<?2
          AND ((m.from_addr=?3 AND ((m.to_addr='phones' AND m.stored_at>=?4) OR m.to_addr IN own))
            OR (m.to_addr=?3 AND m.from_addr IN own))
        UNION
        SELECT m.seq FROM starts s CROSS JOIN messages m ON m.id=s.id
          WHERE m.ticket IS NULL AND m.type='text' AND m.seq<?2 AND m.to_addr=?3 AND m.from_addr IN own
        UNION
        SELECT m.seq FROM starts s CROSS JOIN messages f ON f.id=s.id CROSS JOIN messages m ON m.reply_to=f.id
          WHERE f.ticket IS NULL AND f.to_addr=?3 AND f.from_addr IN own
            AND m.ticket IS NULL AND m.type='text' AND m.seq<?2 AND m.to_addr=?3 AND m.from_addr IN own
     ) ORDER BY seq DESC LIMIT ?5";

/// The person a phone belongs to.
fn phone_person(c: &rusqlite::Connection, pid: &str) -> rusqlite::Result<Option<String>> {
    Ok(
        c.query_row("SELECT person_id FROM phones WHERE id=?1", [pid], |r| {
            r.get(0)
        })
        .optional()?
        .flatten(),
    )
}

async fn workspaces(State(app): State<AppState>, h: HeaderMap) -> Res<Packed> {
    let c = app.db.lock().unwrap();
    let (pid, _, ws) = auth::phone(&c, &h)?;
    let open = open_questions(&c, &pid, &ws)?;
    let hidden = match phone_person(&c, &pid)? {
        Some(p) => crate::places::hidden_of(&c, &p)?,
        None => vec![],
    };
    let mut items = vec![];
    for w in &ws {
        let card = c
            .query_row(
                &format!("SELECT {} FROM workspaces WHERE id=?1", store::WS_CARD_COLS),
                [w],
                store::ws_card,
            )
            .optional()?;
        if let Some(mut card) = card {
            crate::look::add_to(&c, &mut card, false);
            card["open_questions"] = open.iter().filter(|m| &m.from == w).count().into();
            card["muted_until"] = store::muted_until(&c, &pid, w);
            card["can"] = store::phone_can(&c, &pid, w);
            // ORCH-2846: who on this phone's list may be added to a chat this workspace hosts (no invite)
            card["talks_with"] = ws
                .iter()
                .filter(|o| store::talk_both_ways(&c, w, o))
                .cloned()
                .collect::<Vec<_>>()
                .into();
            crate::phonekeys::add_workspace_key(&c, &mut card);
            // ORCH-3183: too old for the one feed: the phone names it instead of showing stale chats
            card["outdated"] = store::phone_outdated(&c, w).into();
            // ORCH-5923: does its orch answer a search from the phone
            card["ticket_search"] = store::answers(&c, w, "find").into();
            // ORCH-3542: the Start tab: its dashboard address and what it pinned in Publish
            crate::pins::add_to_phone_card(&c, &app.key, &mut card);
            // ORCH-4228: its open Spaces (name, goal, counts, chat)
            crate::phonespaces::add_to_phone_card(&c, &app.key, &mut card);
            card["hidden"] = hidden.contains(w).into();
            items.push(card);
        }
    }
    Ok(packed(&h, json!({"items": items, "next": null})))
}

async fn questions(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Packed> {
    let limit = q
        .get("limit")
        .and_then(|l| l.parse::<usize>().ok())
        .unwrap_or(50)
        .clamp(1, 100);
    let after = after_cursor(&q)?;
    let c = app.db.lock().unwrap();
    let (pid, _, ws) = auth::phone(&c, &h)?;
    let rows: Vec<store::Msg> = open_questions(&c, &pid, &ws)?
        .into_iter()
        .filter(|m| m.seq < after)
        .collect();
    let more = rows.len() > limit;
    let rows = &rows[..rows.len().min(limit)];
    let items: Vec<Value> = rows
        .iter()
        .filter_map(|m| {
            let msg = store::deliverable_json(&app.key, m)?; // ORCH-3731: held back when it cannot be opened
            Some(json!({"message": msg, "workspace_name": store::ws_name(&c, &m.from)}))
        })
        .collect();
    let next = if more {
        rows.last().map(|m| encode_cursor(m.seq))
    } else {
        None
    };
    Ok(packed(&h, json!({"items": items, "next": next})))
}

/// The `after` cursor of a newest-first list (`next` of the page before); none = from the newest. ORCH-3731: a
/// cursor that does not read is refused, never taken for "from the newest" (a client would repeat page one).
fn after_cursor(q: &HashMap<String, String>) -> Res<i64> {
    match q.get("after").filter(|a| !a.is_empty()) {
        None => Ok(i64::MAX),
        Some(a) => decode_cursor(a).ok_or_else(|| {
            invalid("`after` is not a cursor of this list. Use `next` from the page before, or leave it out.")
        }),
    }
}

/// `GET /v1/phone/messages`: text messages between this phone and the workspaces on its list, newest first:
/// what workspaces sent to this phone or to `phones`, and what this phone sent. With `workspace` + `ticket`, only
/// that ticket's (ORCH-6290), and the answer names the ticket so a phone can tell an older relay ignored it.
async fn messages(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Packed> {
    let limit = q
        .get("limit")
        .and_then(|l| l.parse::<usize>().ok())
        .unwrap_or(50)
        .clamp(1, 100);
    let after = after_cursor(&q)?;
    let workspace = q.get("workspace").filter(|w| !w.is_empty());
    let ticket = q.get("ticket").filter(|t| !t.is_empty());
    if ticket.is_some() && workspace.is_none() {
        return Err(invalid("`ticket` needs `workspace`."));
    }
    let c = app.db.lock().unwrap();
    let (pid, _, ws) = auth::phone(&c, &h)?;
    // Filter by sender/peer and time in SQL (indexed); broadcasts only from after this phone paired (L3).
    let reads = crate::webapp::reads(&c, &pid)?;
    let since = reads.since;
    let mut rows: Vec<crate::store::Msg> = match (ticket, workspace) {
        // A workspace that is not on the list answers like an unknown one: an empty list.
        (Some(_), Some(w)) if !ws.contains(w) => vec![],
        (Some(t), Some(w)) => c
            .prepare_cached(TICKET_MESSAGES_SQL)?
            .query_map(
                params![reads.ids_json(), after, w, since, limit as i64 + 1, t],
                msg_from_row,
            )?
            .collect::<Result<_, _>>()?,
        _ => {
            let list = serde_json::to_string(&ws).unwrap_or("[]".into());
            c.prepare_cached(MESSAGES_SQL)?
                .query_map(
                    params![reads.ids_json(), after, list, since, limit as i64 + 1],
                    msg_from_row,
                )?
                .collect::<Result<_, _>>()?
        }
    };
    let more = rows.len() > limit;
    rows.truncate(limit);
    let items: Vec<Value> = rows
        .iter()
        .filter_map(|m| {
            let msg = store::deliverable_json(&app.key, m)?; // ORCH-3731: held back when it cannot be opened
                                                             // a General text the ticket answered stays in General: alone on a ticket page it would stand in that chat with a gap
            if ticket.is_some() && m.ticket.is_none() && msg["body"]["general"] == true {
                return None;
            }
            let own = reads.ids.contains(&m.from);
            let peer = if own { &m.to } else { &m.from };
            // Receipts exist on the phone's own texts only.
            let client_id = if own {
                store::open_payload(&app.key, m).0["client_id"].clone()
            } else {
                Value::Null
            };
            let delivered_at = match (own, m.acked_at) {
                (true, Some(t)) => Value::from(fmt_time(t)),
                _ => Value::Null,
            };
            Some(
                json!({"message": msg, "workspace_name": store::ws_name(&c, peer),
                "delivered_at": delivered_at, "client_id": client_id}),
            )
        })
        .collect();
    let next = if more {
        rows.last().map(|m| encode_cursor(m.seq))
    } else {
        None
    };
    let mut out = json!({"items": items, "next": next});
    if let Some(t) = ticket {
        out["ticket"] = json!(t);
    }
    Ok(packed(&h, out))
}

/// The v2 items of a phone, oldest first (?1 JSON list of device ids (`webapp::reads`), ?2 seq cursor, ?3 JSON workspace list, ?4 paired-at,
/// ?5 batch size): what its workspaces sent to it or to `phones`, what it sent to them, and the commands sent to
/// its workspaces (their cards: the phone's person decides them, §5.4). Each part gives at most one page of
/// sequence numbers (the earliest of each is enough for the earliest of all), UNION drops a number two parts both
/// find, and only that one page of messages is read: the work is bounded by the page, not by the history.
pub const ITEMS_SQL: &str = "SELECT seq,id,from_addr,to_addr,type,created_at,ticket,reply_to,payload,acked_at
     FROM messages WHERE seq IN (
       SELECT seq FROM (
        SELECT seq FROM (SELECT m.seq FROM json_each(?3) j CROSS JOIN messages m
          WHERE m.type LIKE 'm2:%' AND m.to_addr='phones' AND m.from_addr=j.value AND m.stored_at>=?4 AND m.seq>?2
          ORDER BY m.seq LIMIT ?5)
        UNION
        SELECT seq FROM (SELECT m.seq FROM json_each(?3) j CROSS JOIN json_each(?1) d CROSS JOIN messages m
          WHERE m.type LIKE 'm2:%' AND m.to_addr=d.value AND m.from_addr=j.value AND m.seq>?2
          ORDER BY m.seq LIMIT ?5)
        UNION
        SELECT seq FROM (SELECT m.seq FROM json_each(?3) j CROSS JOIN json_each(?1) d CROSS JOIN messages m
          WHERE m.type LIKE 'm2:%' AND m.from_addr=d.value AND m.to_addr=j.value AND m.seq>?2
          ORDER BY m.seq LIMIT ?5)
        UNION
        SELECT seq FROM (SELECT m.seq FROM json_each(?3) j CROSS JOIN messages m
          WHERE m.type LIKE 'm2:command:%' AND m.to_addr=j.value AND m.stored_at>=?4 AND m.seq>?2
          ORDER BY m.seq LIMIT ?5)
       ) ORDER BY seq LIMIT ?5
     ) ORDER BY seq ASC";

/// `GET /v1/phone/items?after=&limit=`: the phone's orch.msg/2 items in the order the relay stored them, oldest
/// first, so state folds in order (message-standard.md §6): messages, requests, state (read, item, grant) and
/// the command cards of its workspaces. Filtered by the phone's workspace list as it is at read time. `next` is
/// the place after the last item (send it as `after` next time); `null` = nothing new, keep the one you have.
async fn items(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Packed> {
    let limit = q
        .get("limit")
        .and_then(|l| l.parse::<usize>().ok())
        .unwrap_or(100)
        .clamp(1, 200);
    let after = match q.get("after") {
        None => 0,
        Some(c) => {
            decode_cursor(c).ok_or_else(|| invalid("`after` is not a place in this list."))?
        }
    };
    let c = app.db.lock().unwrap();
    let (pid, _, ws) = auth::phone(&c, &h)?;
    let reads = crate::webapp::reads(&c, &pid)?;
    let since = reads.since;
    let list = serde_json::to_string(&ws).unwrap_or("[]".into());
    let mut st = c.prepare(ITEMS_SQL)?;
    let mut rows: Vec<crate::store::Msg> = st
        .query_map(
            params![reads.ids_json(), after, list, since, limit as i64 + 1],
            msg_from_row,
        )?
        .collect::<Result<_, _>>()?;
    let more = rows.len() > limit;
    rows.truncate(limit);
    let items: Vec<Value> = rows
        .iter()
        .filter_map(|m| {
            let msg = store::deliverable_json(&app.key, m)?; // ORCH-3731: held back when it cannot be opened
                                                             // the workspace the item belongs to: the other side, or for a command card its target
            let peer = if crate::fanout::is_device(&m.from) || m.typ.starts_with("m2:command:") {
                &m.to
            } else {
                &m.from
            };
            Some(json!({"message": msg, "workspace_name": store::ws_name(&c, peer)}))
        })
        .collect();
    let next = rows.last().map(|m| encode_cursor(m.seq));
    Ok(packed(
        &h,
        json!({"items": items, "next": next, "more": more}),
    ))
}

/// Work-update texts for a phone, newest first (?1 JSON list of device ids, ?2 JSON workspace list, ?3 paired-at, ?4 ticket or NULL,
/// ?5 seq cursor, ?6 batch size). The same messages table as `MESSAGES_SQL`, only what workspaces sent.
/// Most rows opened (decrypted) for one `/v1/phone/updates` request.
const MAX_SCAN: usize = 2000;

const UPDATES_SQL: &str =
    "SELECT seq,id,from_addr,to_addr,type,created_at,ticket,reply_to,payload,acked_at FROM (
        SELECT m.* FROM json_each(?2) j CROSS JOIN messages m
          WHERE m.type='text' AND m.to_addr='phones' AND m.from_addr=j.value AND m.stored_at>=?3
            AND (?4 IS NULL OR m.ticket=?4) AND m.seq<?5
        UNION ALL
        SELECT m.* FROM json_each(?2) j CROSS JOIN json_each(?1) d CROSS JOIN messages m
          WHERE m.type='text' AND m.to_addr=d.value AND m.from_addr=j.value
            AND (?4 IS NULL OR m.ticket=?4) AND m.seq<?5
     ) ORDER BY seq DESC LIMIT ?6";

/// `GET /v1/phone/updates`: a read view over the stored texts that carry `body.update` (relay-api.md). Nothing is written.
async fn updates(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Packed> {
    let limit = q
        .get("limit")
        .and_then(|l| l.parse::<usize>().ok())
        .unwrap_or(50)
        .clamp(1, 100);
    let workspace = q.get("workspace").filter(|w| !w.is_empty());
    let ticket = q.get("ticket").filter(|t| !t.is_empty());
    let after = q.get("after").filter(|a| !a.is_empty());
    if ticket.is_some() && workspace.is_none() {
        return Err(invalid("`ticket` needs `workspace`."));
    }
    // ORCH-3730: the lock is held for the reads only; payloads are opened with it released (see `batch` below)
    let c = app.db.lock().unwrap();
    let (pid, _, ws) = auth::phone(&c, &h)?;
    // A workspace that is not on the list answers like an unknown one: an empty list.
    let list: Vec<String> = match workspace {
        Some(w) if ws.contains(w) => vec![w.clone()],
        Some(_) => vec![],
        None => ws,
    };
    let bad_after = || invalid("`after` is not an update of this ticket.");
    if list.is_empty() {
        return if after.is_some() && ticket.is_some() {
            Err(bad_after())
        } else {
            Ok(packed(&h, json!({"items": [], "next": null})))
        };
    }
    let reads = crate::webapp::reads(&c, &pid)?;
    let since = reads.since;
    let list_json = serde_json::to_string(&list).unwrap_or("[]".into());
    // Walk the filtered view newest first, in batches, and keep the texts with `body.update`.
    let mut cursor = i64::MAX;
    if let (Some(a), Some(t), Some(w)) = (after, ticket, workspace) {
        // `after` must be an update of this ticket in this phone's view; its seq is the cursor (no walking).
        let m: Option<store::Msg> = c
            .query_row(
                &format!("SELECT {MSG_COLS} FROM messages WHERE id=?1 AND type='text' AND ticket=?2 AND from_addr=?3 AND ((to_addr='phones' AND stored_at>=?5) OR to_addr IN (SELECT value FROM json_each(?4)))"),
                params![a, t, w, reads.ids_json(), since],
                msg_from_row,
            )
            .optional()?;
        match m {
            Some(m) if store::open_payload(&app.key, &m).0["update"].is_object() => cursor = m.seq,
            _ => return Err(bad_after()),
        }
    }
    let mut scanned = 0usize;
    let mut out: Vec<(store::Msg, Value)> = vec![];
    let mut seen = std::collections::HashSet::new();
    let mut more = false;
    let mut titles: Vec<Option<String>> = vec![];
    // grouped: the newest ticket_view of each ticket (a newer update without one keeps the last snapshot)
    let mut views: Vec<Value> = vec![];
    let mut extra = 0;
    drop(c);
    let batch = |cursor: i64| -> rusqlite::Result<Vec<store::Msg>> {
        let c = app.db.lock().unwrap();
        let mut st = c.prepare_cached(UPDATES_SQL)?;
        let rows = st
            .query_map(
                params![reads.ids_json(), list_json, since, ticket, cursor, 200i64],
                msg_from_row,
            )?
            .collect::<Result<_, _>>();
        rows
    };
    'scan: loop {
        let rows: Vec<store::Msg> = batch(cursor)?;
        let Some(last) = rows.last() else { break };
        cursor = last.seq;
        for m in rows {
            // Hard cap on rows opened per request, whatever was found.
            scanned += 1;
            if scanned > MAX_SCAN {
                more = ticket.is_some() && !out.is_empty();
                break 'scan;
            }
            let (body, top) = store::open_payload(&app.key, &m);
            // General receipts (ack/working without a ticket) are not part of this per-ticket view.
            if !body["update"].is_object() || m.ticket.is_none() {
                continue;
            }
            let mut body = body;
            // the ticket's display key (message `key`, e.g. DM1-12) rides along for the item
            body["__key"] = top
                .get("key")
                .and_then(crate::rules::ticket_key)
                .map(Value::from)
                .unwrap_or(Value::Null);
            if ticket.is_some() {
                if out.len() == limit {
                    more = true;
                    break 'scan;
                }
                out.push((m, body));
            } else {
                // Grouped: the newest update per (workspace, ticket); its title falls back to the newest
                // titled update of that ticket (looked for in a bounded number of older rows).
                let key = (m.from.clone(), m.ticket.clone());
                if seen.insert(key.clone()) {
                    if out.len() < limit {
                        out.push((m, body));
                    }
                } else if let Some(i) = out
                    .iter()
                    .position(|(o, _)| (o.from.clone(), o.ticket.clone()) == key)
                {
                    if titles[i].is_none() {
                        titles[i] = body["update"]["title"].as_str().map(String::from);
                    }
                    if views[i].is_null() {
                        views[i] = body["ticket_view"].clone();
                    }
                }
                if titles.len() < out.len() {
                    titles.push(
                        out.last()
                            .and_then(|(_, b)| b["update"]["title"].as_str().map(String::from)),
                    );
                    views.push(
                        out.last()
                            .map_or(Value::Null, |(_, b)| b["ticket_view"].clone()),
                    );
                }
                if out.len() == limit {
                    extra += 1;
                    if extra > 1000
                        || (titles.iter().all(|t| t.is_some())
                            && views.iter().all(|v| !v.is_null()))
                    {
                        break 'scan;
                    }
                }
            }
        }
    }
    let next = if more {
        out.last().map(|(m, _)| Value::from(m.id.clone()))
    } else {
        None
    };
    let c = app.db.lock().unwrap();
    let items: Vec<Value> = out
        .iter()
        .enumerate()
        .map(|(i, (m, b))| {
            let u = &b["update"];
            json!({"id": m.id, "workspace": m.from, "workspace_name": store::ws_name(&c, &m.from),
                "ticket": m.ticket, "key": b["__key"], "kind": u["kind"],
                "title": if ticket.is_some() { u["title"].clone() } else { titles.get(i).cloned().flatten().into() }, "text": b["text"],
                "reply_to": m.reply_to, "at": m.created_at,
                "ticket_view": if ticket.is_some() { b["ticket_view"].clone() } else { views.get(i).cloned().unwrap_or(Value::Null) }})
        })
        .collect();
    Ok(packed(&h, json!({"items": items, "next": next})))
}

/// `GET /v1/phone/blobs/<id>`: a proof file named in a `body.ticket_view` of a text that a workspace on this phone's
/// list sent to it or to `phones` (same filter as `/v1/phone/messages`), uploaded by that workspace. Else 404.
/// A file of a ticket's page (`person`) stays readable when a newer page without it hides that one (ORCH-5924): the
/// app keeps the file on the ticket.
async fn blob(
    State(app): State<AppState>,
    h: HeaderMap,
    axum::extract::Path(id): axum::extract::Path<String>,
) -> Res<axum::response::Response> {
    use axum::response::IntoResponse;
    let none = || not_found("No such file.");
    if !valid_id(&id, "b_", 16) {
        return Err(none());
    }
    {
        let c = app.db.lock().unwrap();
        let (pid, _, ws) = auth::phone(&c, &h)?;
        let reads = crate::webapp::reads(&c, &pid)?;
        let ok: bool = c.query_row(
            &format!("SELECT EXISTS(SELECT 1 FROM blobs WHERE id=?1 AND uploader IN (SELECT value FROM json_each(?4)))
             OR EXISTS(SELECT 1 FROM view_blobs v JOIN messages m ON m.id=v.msg_id JOIN blobs b ON b.id=v.blob_id
               WHERE v.blob_id=?1 AND m.type IN ('text','question') AND b.uploader=m.from_addr
                 AND m.from_addr IN (SELECT value FROM json_each(?2))
                 AND ((m.to_addr='phones' AND m.stored_at>=?3) OR m.to_addr IN (SELECT value FROM json_each(?4))))
             OR EXISTS(SELECT 1 FROM view_blobs v JOIN messages m ON m.id=v.msg_id JOIN blobs b ON b.id=v.blob_id
               WHERE v.blob_id=?1 AND m.type LIKE 'm2:%' AND b.uploader=m.from_addr AND (m.stored_at>=?3 OR {})
                 AND m.seq IN (SELECT f.seq FROM fan_rows f JOIN json_each(?2) j ON f.ws=j.value
                   WHERE f.dev=1 OR EXISTS(SELECT 1 FROM ticket_snaps t WHERE t.seq=f.seq AND t.to_addr='person')))",
                crate::feed::open_ask("m", "?3", "?5")), // the pictures of a question the feed shows (ORCH-6634)
            params![id, serde_json::to_string(&ws).unwrap_or("[]".into()), reads.since, reads.ids_json(), fmt_time(reads.since)],
            |r| r.get(0),
        )?;
        if !ok {
            return Err(none());
        }
    }
    let raw = tokio::fs::read(app.blob_path(&id))
        .await
        .map_err(|_| none())?;
    let plain = crate::crypto::open(&app.key, &id, &raw)
        .ok_or_else(|| internal("blob does not decrypt"))?;
    Ok((
        [
            (axum::http::header::CONTENT_TYPE, "application/octet-stream"),
            (axum::http::header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
            (axum::http::header::CONTENT_DISPOSITION, "attachment"),
        ],
        plain,
    )
        .into_response())
}

// ---------- phone app v3 ----------

const MSG_SCHEMA_ID: &str = "https://orch.severin.io/contracts/message.schema.json";
const PHONE_SCHEMA_ID: &str = "https://orch.severin.io/contracts/phone-api.schema.json";
const DEFS: [&str; 8] = [
    "heartbeat_request",
    "control_request",
    "send_request",
    "answer_request",
    "settings_patch_request",
    "group_mute_request",
    "ticket_news_request",
    "workspace_patch_request",
];

/// Request bodies are checked against `phone-api.schema.json` (the contract), one `$defs` entry each.
fn schemas() -> &'static HashMap<&'static str, jsonschema::JSONSchema> {
    static S: std::sync::OnceLock<HashMap<&'static str, jsonschema::JSONSchema>> =
        std::sync::OnceLock::new();
    S.get_or_init(|| {
        let msg: Value = serde_json::from_str(include_str!("../../contracts/message.schema.json"))
            .expect("message schema");
        let phone: Value =
            serde_json::from_str(include_str!("../../contracts/phone-api.schema.json"))
                .expect("phone schema");
        DEFS.iter()
            .map(|d| {
                let root = json!({"$ref": format!("{PHONE_SCHEMA_ID}#/$defs/{d}")});
                let s = jsonschema::JSONSchema::options()
                    .should_validate_formats(true)
                    .with_document(MSG_SCHEMA_ID.into(), msg.clone())
                    .with_document(PHONE_SCHEMA_ID.into(), phone.clone())
                    .compile(&root)
                    .expect("compile phone schema");
                (*d, s)
            })
            .collect()
    })
}

pub(crate) fn check(def: &str, v: &Value) -> Res<()> {
    match schemas()[def].validate(v) {
        Ok(()) => Ok(()),
        Err(errs) => Err(invalid(
            errs.take(3)
                .map(|e| format!("{} ({})", e, e.instance_path))
                .collect::<Vec<_>>()
                .join("; "),
        )),
    }
}

/// The id of the message this phone already stored under `client_id` (one namespace across send and answer).
fn client_dup(c: &rusqlite::Connection, pid: &str, cid: &str) -> rusqlite::Result<Option<String>> {
    c.query_row(
        "SELECT msg_id FROM phone_client_ids WHERE phone=?1 AND client_id=?2",
        [pid, cid],
        |r| r.get(0),
    )
    .optional()
}

fn remember_client_id(
    c: &rusqlite::Connection,
    pid: &str,
    cid: &str,
    msg_id: &str,
) -> rusqlite::Result<()> {
    c.execute(
        "INSERT INTO phone_client_ids(phone,client_id,msg_id) VALUES(?1,?2,?3)",
        [pid, cid, msg_id],
    )?;
    Ok(())
}

async fn answer(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let mut v = parse_body(&body)?;
    // The phone's signature over the answer (ORCH-1204 c9), checked once the body is built.
    let envelope = v.as_object_mut().and_then(|o| o.remove("envelope"));
    let (id, cid) = {
        let c = app.db.lock().unwrap();
        let (pid, name, ws) = auth::phone(&c, &h)?;
        // A retry of the same client_id is a duplicate, checked before the 409 and whatever the body says.
        if let Some(cid) = v["client_id"].as_str() {
            if let Some(old) = client_dup(&c, &pid, cid)? {
                return Ok((
                    StatusCode::OK,
                    Json(json!({"id": old, "client_id": cid, "duplicate": true})),
                ));
            }
        }
        check("answer_request", &v)?;
        let qid = v["question_message_id"].as_str().unwrap_or("");
        let text = v["answer"].as_str().unwrap_or("");
        let cid = v["client_id"].as_str().map(String::from);
        let q = store::get_msg(&c, qid)?
            .filter(|q| {
                q.typ == "question" && (q.to == "phones" || q.to == pid) && ws.contains(&q.from)
            })
            .ok_or_else(|| not_found("No such question."))?;
        // ORCH-2798: nothing is stored for an unlinked workspace, also not an answer to its question
        if crate::idle::unlinked(&c, &q.from) {
            return Err(not_allowed(crate::idle::unlinked_refusal(&c, &q.from)));
        }
        // ORCH-4140: a web browser needs a fresh code to approve (Always, a permission, Merge)
        if crate::webapp::is_web(&c, &pid) {
            let (qb, _) = store::open_payload(&app.key, &q);
            crate::webapp::check_step_up_v1(&c, &pid, &qb, text, &v["verdict"])?;
        }
        // The database lock makes check + insert one step: the first answer wins.
        let prev = c
            .query_row(
                &format!("SELECT {MSG_COLS} FROM messages WHERE reply_to=?1 AND type='answer' ORDER BY seq LIMIT 1"),
                [qid],
                msg_from_row,
            )
            .optional()?;
        if let Some(p) = prev {
            let (b, _) = store::open_payload(&app.key, &p);
            // ORCH-3731: the same answer again from this phone (a retry after a lost reply, without or with
            // another client_id) is a duplicate: the same signed bytes, or the same words when unsigned
            if p.from == pid {
                let stored: Option<String> = c
                    .query_row(
                        "SELECT sig_digest FROM messages WHERE id=?1",
                        [&p.id],
                        |r| r.get(0),
                    )
                    .optional()?
                    .flatten();
                let same = match envelope.as_ref().and_then(|e| e["signed"].as_str()) {
                    Some(signed) => {
                        use base64::Engine;
                        use sha2::{Digest, Sha256};
                        base64::engine::general_purpose::URL_SAFE_NO_PAD
                            .decode(signed)
                            .ok()
                            .is_some_and(|bytes| stored == Some(hex::encode(Sha256::digest(bytes))))
                    }
                    // unsigned: the same words, the same verdict and discard, and nothing else in the request
                    None => {
                        let plain = v.as_object().is_some_and(|o| {
                            o.keys().all(|k| {
                                matches!(
                                    k.as_str(),
                                    "question_message_id"
                                        | "answer"
                                        | "client_id"
                                        | "verdict"
                                        | "discard"
                                )
                            })
                        });
                        let flag = |x: &Value| x == &json!(true);
                        stored.is_none()
                            && plain
                            && b["answer"].as_str() == Some(text)
                            && b["verdict"] == v["verdict"]
                            && flag(&b["discard"]) == flag(&v["discard"])
                    }
                };
                if same {
                    return Ok((
                        StatusCode::OK,
                        Json(json!({"id": p.id, "client_id": cid, "duplicate": true})),
                    ));
                }
            }
            return Err(already_answered(format!(
                "This question was already answered: {}.",
                b["answer"].as_str().unwrap_or("")
            )));
        }
        // The workspace took this question back: closed, nothing stored (relay-api.md "Question taken back").
        if let Some(reason) = store::taken_back_reason(&c, &app.key, qid)? {
            return Err(taken_back(format!(
                "This question was taken back: {reason}"
            )));
        }
        let (qb, qextra) = store::open_payload(&app.key, &q);
        // A verdict (relay-api.md "Review cards on the phone"): only on a question with a digest, naming exactly that
        // digest, at most 8 KB, every voice file and added file an upload of this phone (another's, a workspace's or an unknown blob
        // answers the same 404).
        let verdict = &v["verdict"];
        let mut named: Vec<&str> = vec![];
        if !verdict.is_null() {
            if qb["digest"].as_str().is_none() || verdict["digest"] != qb["digest"] {
                return Err(invalid(
                    "This answer's verdict does not fit the question it answers.",
                ));
            }
            if crate::rules::compact_len(verdict) > crate::rules::MAX_VERDICT {
                return Err(invalid("The verdict is bigger than 8 KB."));
            }
            for vo in verdict["note"]["words"]["voice"]
                .as_array()
                .into_iter()
                .flatten()
            {
                let b = vo["blob_id"].as_str().unwrap_or("");
                let own: bool = c.query_row(
                    "SELECT EXISTS(SELECT 1 FROM blobs WHERE id=?1 AND uploader=?2)",
                    [b, &pid],
                    |r| r.get(0),
                )?;
                if !own {
                    return Err(not_found("Upload the file first (POST /v1/phone/blobs)."));
                }
                named.push(b);
            }
            // Pictures, files and recordings added to the answer: the same rule, and the size must be the upload's.
            for fl in verdict["note"]["files"].as_array().into_iter().flatten() {
                let b = fl["blob_id"].as_str().unwrap_or("");
                let stored: Option<i64> = c
                    .query_row(
                        "SELECT size FROM blobs WHERE id=?1 AND uploader=?2",
                        [b, &pid],
                        |r| r.get(0),
                    )
                    .optional()?;
                match stored {
                    None => return Err(not_found("Upload the file first (POST /v1/phone/blobs).")),
                    Some(n) if Some(n) != fl["size"].as_i64() => {
                        return Err(invalid(
                            "An attachment's size does not match the uploaded file.",
                        ))
                    }
                    _ => named.push(b),
                }
            }
        }
        // Discard (relay-api.md "Discard on the phone", ORCH-3336): only on a ticket question (q<n>); the schema
        // already refuses it together with a verdict.
        let discard = v["discard"] == json!(true);
        if discard
            && !qb["question_id"].as_str().is_some_and(|s| {
                s.len() > 1 && s.starts_with('q') && s[1..].bytes().all(|b| b.is_ascii_digit())
            })
        {
            return Err(invalid("Only a ticket question can be discarded."));
        }
        // A signed answer names the phone by its id: the one name it can sign without trusting a label it picked.
        let by = if envelope.is_some() {
            format!("human:{pid}")
        } else {
            format!("human:{name}")
        };
        let mut abody =
            json!({"question_id": qb["question_id"], "answer": text, "answered_by": by});
        if !verdict.is_null() {
            abody["verdict"] = verdict.clone();
        }
        if discard {
            abody["discard"] = json!(true);
        }
        if let Some(cid) = &cid {
            abody["client_id"] = cid.clone().into();
        }
        let named_ids: Vec<String> = named.iter().map(|b| b.to_string()).collect();
        let gate = crate::phonegate::check_answer(
            &c,
            &pid,
            envelope,
            &q,
            &qb["question_id"],
            &abody,
            &named_ids,
        )?;
        if let crate::phonegate::Gate::Duplicate(old) = gate {
            return Ok((
                StatusCode::OK,
                Json(json!({"id": old, "client_id": cid, "duplicate": true})),
            ));
        }
        let ticket_key = qextra.get("key").and_then(crate::rules::ticket_key);
        let tx = c.unchecked_transaction()?;
        let id = if let crate::phonegate::Gate::Signed {
            id,
            envelope,
            digest,
        } = gate
        {
            // The signed id and body as the phone wrote them; the envelope goes to the workspace unchanged.
            if c.query_row("SELECT 1 FROM messages WHERE id=?1", [&id], |_| Ok(()))
                .optional()?
                .is_some()
            {
                return Err(conflict(
                    "This message id was already used for another message.",
                ));
            }
            let mut m = json!({"schema": "orch.msg/1", "id": id, "from": pid, "to": q.from, "type": "answer",
                "created_at": fmt_time(now()), "body": abody, "reply_to": qid, "envelope": envelope});
            if let Some(t) = q.ticket.as_deref() {
                m["ticket"] = t.into();
                if let Some(k) = ticket_key {
                    m["key"] = k.into();
                }
            }
            store::insert_message(&c, &app.key, &m, "")?;
            crate::phonegate::mark(&c, &id, &digest)?;
            id
        } else {
            let m = store::system_message_with_key(
                ticket_key,
                &c,
                &app.key,
                &pid,
                &q.from,
                "answer",
                q.ticket.as_deref(),
                Some(qid),
                abody,
            )?;
            m["id"].as_str().unwrap().to_string()
        };
        if let Some(cid) = &cid {
            remember_client_id(&c, &pid, cid, &id)?;
        }
        let accepts = qb["review"] == true && text == "accept";
        crate::news::kept(crate::news::own_answer(
            &c,
            &pid,
            &q.from,
            q.ticket.as_deref(),
            accepts,
        ));
        // The workspace this answer goes to may read its voice and added files (GET /v1/blobs/<id>); they are used, not purged.
        for b in &named {
            c.execute(
                "INSERT OR IGNORE INTO phone_blobs(blob_id,msg_id) VALUES(?1,?2)",
                params![b, id],
            )?;
        }
        tx.commit()?;
        (id, cid)
    };
    app.notify.notify_waiters();
    Ok((
        StatusCode::CREATED,
        Json(json!({"id": id, "client_id": cid})),
    ))
}

/// Blob ids a send request names, with the size an attachment claims: attachments, `voice.blob_id`, pins' `voice_blob_id`.
fn named_blobs(v: &Value) -> Vec<(String, Option<i64>)> {
    let mut out = vec![];
    for a in v["attachments"].as_array().into_iter().flatten() {
        if let Some(b) = a["blob_id"].as_str() {
            out.push((b.to_string(), Some(a["size"].as_i64().unwrap_or(-1))));
        }
    }
    if let Some(b) = v["voice"]["blob_id"].as_str() {
        out.push((b.to_string(), None));
    }
    for p in v["feedback"]["pins"].as_array().into_iter().flatten() {
        if let Some(b) = p["voice_blob_id"].as_str() {
            out.push((b.to_string(), None));
        }
    }
    out
}

async fn send(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let mut v = parse_body(&body)?;
    // The phone's signature (ORCH-1204), checked below once the body is built.
    let envelope = v.as_object_mut().and_then(|o| o.remove("envelope"));
    let (id, team) = {
        let c = app.db.lock().unwrap();
        let (pid, _, ws) = auth::phone(&c, &h)?;
        if let Some(cid) = v["client_id"].as_str() {
            if let Some(old) = client_dup(&c, &pid, cid)? {
                let mut out = json!({"id": old, "client_id": cid, "duplicate": true});
                // A retry after a lost reply still says whether the stored text kept the team choice.
                let stored = c
                    .query_row(
                        &format!("SELECT {MSG_COLS} FROM messages WHERE id=?1"),
                        [&old],
                        msg_from_row,
                    )
                    .optional()?;
                if stored.is_some_and(|m| store::open_payload(&app.key, &m).0.get("team").is_some())
                {
                    out["team"] = true.into();
                }
                return Ok((StatusCode::OK, Json(out)));
            }
        }
        check("send_request", &v)?;
        let to = v["to"].as_str().unwrap_or("");
        let cid = v["client_id"].as_str();
        if !store::phone_may_send(&c, &ws, to) {
            return Err(not_allowed("This phone may not send to that workspace."));
        }
        // ORCH-5923: an older orch would take a search for a chat text, so it only goes to one that answers it.
        if !v["find"].is_null() && !store::answers(&c, to, "find") {
            return Err(needs_update(format!(
                "{} needs an orch update before its tickets can be searched from the phone.",
                store::ws_name(&c, to).unwrap_or_else(|| "That workspace".into())
            )));
        }
        let ticket = v["ticket"].as_str();
        let reply_to = v["reply_to"].as_str();
        if let Some(r) = reply_to {
            // Only a text of this phone's own conversation with that workspace (the /v1/phone/messages view).
            let reads = crate::webapp::reads(&c, &pid)?;
            let ok: bool = c.query_row(
                "SELECT EXISTS(SELECT 1 FROM messages WHERE id=?1 AND type='text' AND (
                    (from_addr IN (SELECT value FROM json_each(?2)) AND to_addr=?3)
                    OR (from_addr=?3 AND (to_addr IN (SELECT value FROM json_each(?2)) OR (to_addr='phones' AND stored_at>=?4)))))",
                params![r, reads.ids_json(), to, reads.since],
                |r| r.get(0),
            )?;
            // or a line it sent the person's devices on the one feed (`person`), where a group's lines go (ORCH-6736)
            let ok = ok || (crate::feed::on_devices_of(&c, r, to)
                && c.query_row(
                    "SELECT EXISTS(SELECT 1 FROM messages WHERE id=?1 AND type LIKE 'm2:message:%'
                           AND from_addr=?2 AND to_addr='person' AND stored_at>=?3)",
                    params![r, to, reads.since],
                    |r| r.get(0),
                )?);
            if !ok {
                return Err(invalid(
                    "`reply_to` must be a text of your conversation with this workspace.",
                ));
            }
            // ORCH-3546: an extra take of a new topic names a text this phone itself sent there without a ticket.
            if v["join"] == true {
                // a new topic itself: not a General text, a Move, a Load or another take
                let first = c
                    .query_row(
                        &format!(
                            "SELECT {MSG_COLS} FROM messages WHERE id=?1 AND type='text' AND from_addr=?2 AND to_addr=?3
                               AND ticket IS NULL"
                        ),
                        params![r, pid, to],
                        msg_from_row,
                    )
                    .optional()?;
                let own = first.is_some_and(|m| {
                    let body = store::open_payload(&app.key, &m).0;
                    body["general"] != true
                        && ["move", "load", "join", "inbox", "find"]
                            .iter()
                            .all(|k| body.get(*k).is_none())
                });
                if !own {
                    return Err(invalid(
                        "`join` needs `reply_to` = a new topic you started with this workspace.",
                    ));
                }
            }
        }
        // ORCH-3430: a Move names one of this phone's own texts to that workspace (any other id answers the same 404).
        if let Some(item) = v["move"]["item"].as_str() {
            let own: bool = c.query_row(
                "SELECT EXISTS(SELECT 1 FROM messages WHERE id=?1 AND type='text' AND from_addr=?2 AND to_addr=?3)",
                params![item, pid, to],
                |r| r.get(0),
            )?;
            if !own {
                return Err(not_found(
                    "That message is not one of your texts to this workspace.",
                ));
            }
        }
        // Every file must be an upload of this phone (another phone's or an unknown id answers the same 404).
        let blobs = named_blobs(&v);
        for (b, size) in &blobs {
            let stored: Option<i64> = c
                .query_row(
                    "SELECT size FROM blobs WHERE id=?1 AND uploader=?2",
                    [b, &pid],
                    |r| r.get(0),
                )
                .optional()?;
            match (stored, size) {
                (None, _) => {
                    return Err(not_found("Upload the file first (POST /v1/phone/blobs)."))
                }
                (Some(n), Some(claimed)) if n != *claimed => {
                    return Err(invalid(
                        "An attachment's size does not match the uploaded file.",
                    ))
                }
                _ => {}
            }
        }
        let mut b = serde_json::Map::new();
        if let Some(cid) = cid {
            b.insert("client_id".into(), cid.into());
        }
        if v["general"] == true {
            b.insert("general".into(), true.into());
        }
        for k in [
            "text",
            "attachments",
            "voice",
            "location",
            "feedback",
            "move",
            "load",
            "load_file",
            "join",
            "drop",
            "inbox",
            "find",
        ] {
            if !v[k].is_null() {
                b.insert(k.into(), v[k].clone());
            }
        }
        // ORCH-424: the Human review needed choice for the ticket a new topic starts; only on a new topic.
        if let Some(on) = v["human_review"].as_bool() {
            if ticket.is_none() && v["general"] != true {
                b.insert("human_review".into(), on.into());
            }
        }
        // ORCH-1175: the person's Add / @ choice in a ticket chat, copied unchanged (the schema checked its form
        // and that it comes with text and a ticket); the ticket's workspace decides what it does.
        let team = !v["team"].is_null();
        if team {
            b.insert("team".into(), v["team"].clone());
        }
        let body = Value::Object(b);
        // Same schema check as workspace messages.
        let mut cand = json!({"schema": "orch.msg/1", "id": rand_id("m_", 16), "from": pid, "to": to,
            "type": "text", "created_at": fmt_time(now()), "body": body});
        if let Some(t) = ticket {
            cand["ticket"] = t.into();
        }
        if let Some(r) = reply_to {
            cand["reply_to"] = r.into();
        }
        crate::rules::validate_schema(&cand).map_err(invalid)?;
        let blob_ids: Vec<String> = blobs.iter().map(|(b, _)| b.clone()).collect();
        let gate =
            crate::phonegate::check(&c, &pid, envelope, to, ticket, reply_to, &body, &blob_ids)?;
        if let crate::phonegate::Gate::Duplicate(old) = gate {
            return Ok((
                StatusCode::OK,
                Json(json!({"id": old, "client_id": v["client_id"], "duplicate": true})),
            ));
        }
        let tx = c.unchecked_transaction()?;
        let id = if let crate::phonegate::Gate::Signed {
            id,
            envelope,
            digest,
        } = gate
        {
            // The signed id and body as the phone wrote them; the envelope goes to the workspace unchanged.
            if c.query_row("SELECT 1 FROM messages WHERE id=?1", [&id], |_| Ok(()))
                .optional()?
                .is_some()
            {
                return Err(conflict(
                    "This message id was already used for another message.",
                ));
            }
            cand["id"] = id.clone().into();
            cand["envelope"] = envelope;
            store::insert_message(&c, &app.key, &cand, "")?;
            crate::phonegate::mark(&c, &id, &digest)?;
            id
        } else {
            cand = store::system_message(&c, &app.key, &pid, to, "text", ticket, reply_to, body)?;
            cand["id"].as_str().unwrap().to_string()
        };
        crate::news::kept(crate::news::own_line(&c, &pid, &cand));
        if let Some(cid) = cid {
            remember_client_id(&c, &pid, cid, &id)?;
        }
        // The workspace named in this text may read these files (GET /v1/blobs/<id>).
        for (b, _) in &blobs {
            c.execute(
                "INSERT OR IGNORE INTO phone_blobs(blob_id,msg_id) VALUES(?1,?2)",
                [b, &id],
            )?;
        }
        tx.commit()?;
        (id, team)
    };
    app.notify.notify_waiters();
    let cid = v["client_id"].clone();
    let mut out = json!({"id": id, "client_id": cid});
    if team {
        out["team"] = true.into();
    }
    Ok((StatusCode::CREATED, Json(out)))
}

/// Largest phone upload: 25 MB.
pub const MAX_PHONE_BLOB: usize = 25 * 1024 * 1024;
/// Most bytes one phone may upload in 24 hours: 1 GB.
const PHONE_UPLOAD_DAY: i64 = 1024 * 1024 * 1024;
/// Slowest average upload speed (bytes per second) allowed after the grace time (else 408).
const MIN_UPLOAD_BPS: f64 = 16.0 * 1024.0;
/// Whole body at most this long (else 408).
const UPLOAD_TOTAL: std::time::Duration = std::time::Duration::from_secs(300);

/// The phone's one upload in flight; freed when the request ends, however it ends.
struct UploadSlot {
    app: AppState,
    pid: String,
}

impl Drop for UploadSlot {
    fn drop(&mut self) {
        self.app.upload_inflight.lock().unwrap().remove(&self.pid);
    }
}

/// Set on a request whose upload slot and day budget `webapp::session_layer` already holds (it has to read a web
/// browser's body for the proof, so it reserves first, ORCH-4843).
#[derive(Clone)]
pub(crate) struct UploadReserved;

/// What one upload holds; given back when dropped.
pub(crate) struct UploadHold<'a> {
    _slot: UploadSlot,
    _permit: tokio::sync::SemaphorePermit<'a>,
}

fn announced_len(h: &HeaderMap) -> Res<Option<usize>> {
    let announced = h
        .get(axum::http::header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<usize>().ok());
    if announced.is_some_and(|n| n > MAX_PHONE_BLOB) {
        return Err(too_large("Files can be at most 25 MB."));
    }
    Ok(announced)
}

/// One upload at a time per phone, a daily budget that counts what is in flight, and one of the relay's few
/// memory slots. Called before a body byte is read.
pub(crate) async fn reserve_upload<'a>(
    app: &'a AppState,
    pid: &str,
    h: &HeaderMap,
) -> Res<UploadHold<'a>> {
    let announced = announced_len(h)?;
    // The check and the reservation happen together under the database lock.
    let slot = {
        let c = app.db.lock().unwrap();
        let used: i64 = c.query_row(
            "SELECT COALESCE(SUM(size),0) FROM blobs WHERE uploader=?1 AND created_at>?2",
            params![pid, now() - 86400],
            |r| r.get(0),
        )?;
        let want = announced.unwrap_or(MAX_PHONE_BLOB) as i64;
        let mut live = app.upload_inflight.lock().unwrap();
        if live.contains_key(pid) || used + want > PHONE_UPLOAD_DAY {
            return Err(ApiError {
                status: StatusCode::TOO_MANY_REQUESTS,
                code: "rate_limited",
                message: "Too many uploads. Try again later.".into(),
            });
        }
        live.insert(pid.to_string(), want);
        UploadSlot {
            app: app.clone(),
            pid: pid.to_string(),
        }
    };
    // A few uploads in flight per relay (memory); do not wait for ever.
    let permit = tokio::time::timeout(app.upload_wait(), app.upload_slots.acquire())
        .await
        .map_err(|_| ApiError {
            status: StatusCode::SERVICE_UNAVAILABLE,
            code: "busy",
            message: "The relay is busy. Try again in a moment.".into(),
        })?
        .map_err(internal)?;
    Ok(UploadHold {
        _slot: slot,
        _permit: permit,
    })
}

/// The upload's body, at most 25 MB, with the idle, total and minimum-speed limits (a slow one frees its slot).
pub(crate) async fn read_upload(app: &AppState, body: axum::body::Body) -> Res<Vec<u8>> {
    use futures_util::StreamExt;
    let mut buf: Vec<u8> = Vec::new();
    let mut stream = body.into_data_stream();
    let started = std::time::Instant::now();
    let timeout = || ApiError {
        status: StatusCode::REQUEST_TIMEOUT,
        code: "request_timeout",
        message: "The upload took too long.".into(),
    };
    loop {
        let left = UPLOAD_TOTAL.saturating_sub(started.elapsed());
        let next = tokio::time::timeout(left.min(app.upload_idle()), stream.next())
            .await
            .map_err(|_| timeout())?;
        let Some(chunk) = next else { break };
        let chunk = chunk.map_err(|_| invalid("Upload was interrupted."))?;
        // too slow on average (below 16 KB/s once past the grace time): free the slot
        let age = started.elapsed();
        if age
            >= std::time::Duration::from_millis(
                app.upload_grace_ms
                    .load(std::sync::atomic::Ordering::Relaxed),
            )
            && ((buf.len() + chunk.len()) as f64) < MIN_UPLOAD_BPS * age.as_secs_f64()
        {
            return Err(timeout());
        }
        if buf.len() + chunk.len() > MAX_PHONE_BLOB {
            return Err(too_large("Files can be at most 25 MB."));
        }
        buf.extend_from_slice(&chunk);
    }
    Ok(buf)
}

/// `POST /v1/phone/blobs`: raw bytes, stored like workspace blobs (encrypted), uploader = this phone.
async fn upload_blob(
    State(app): State<AppState>,
    reserved: Option<axum::Extension<UploadReserved>>,
    h: HeaderMap,
    body: axum::body::Body,
) -> Res<(StatusCode, Json<Value>)> {
    use sha2::{Digest, Sha256};
    // Authenticate before reading a single body byte.
    let pid = {
        let c = app.db.lock().unwrap();
        auth::phone(&c, &h)?.0
    };
    let _hold = match reserved {
        Some(_) => None,
        None => Some(reserve_upload(&app, &pid, &h).await?),
    };
    let mut buf = read_upload(&app, body).await?;
    if buf.is_empty() {
        return Err(invalid("The file is empty."));
    }
    let size = buf.len();
    let sha = hex::encode(Sha256::digest(&buf));
    let id = rand_id("b_", 16);
    crate::crypto::seal_in_place(&app.key, &id, &mut buf);
    if let Err(e) = tokio::fs::write(app.blob_path(&id), &buf).await {
        let _ = tokio::fs::remove_file(app.blob_path(&id)).await;
        return Err(internal(e));
    }
    drop(buf);
    let ins = app.db.lock().unwrap().execute(
        "INSERT INTO blobs(id,uploader,size,sha256,created_at) VALUES(?1,?2,?3,?4,?5)",
        params![id, pid, size as i64, sha, now()],
    );
    if let Err(e) = ins {
        let _ = tokio::fs::remove_file(app.blob_path(&id)).await;
        return Err(e.into());
    }
    Ok((
        StatusCode::CREATED,
        Json(json!({"blob_id": id, "size": size, "sha256": sha})),
    ))
}

/// The phone's settings plus `msg`: what it told the relay it reads (message-standard.md §7.2; v1 only when it
/// never said). An older relay sends no `msg`: the phone then knows its versions were not taken.
fn settings_json(c: &rusqlite::Connection, pid: &str) -> Value {
    let mut v = store::phone_settings(c, pid);
    v["msg"] = crate::msgv2::caps_or_v1(c, pid);
    v["ticket_news"] = crate::news::list(c, pid).unwrap_or_default().into();
    v
}

async fn get_settings(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let (pid, ..) = auth::phone(&c, &h)?;
    Ok(Json(settings_json(&c, &pid)))
}

/// The highest TTS spend cap a phone may set; larger values are clamped to it.
const MAX_TTS_CAP_USD: f64 = 50.0;

async fn patch_settings(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let (pid, ..) = auth::phone(&c, &h)?;
    check("settings_patch_request", &v)?;
    // parse before any write: a bad time must not leave the other fields half saved
    let mute_all = v.get("mute_all_until").map(mute_until).transpose()?;
    let caps = v.get("msg").map(crate::msgv2::parse_caps).transpose()?;
    let tts_cap = match v.get("tts_cap_usd") {
        None => None,
        Some(n) => match n.as_f64() {
            Some(x) if x.is_finite() && x >= 0.0 => Some(x.min(MAX_TTS_CAP_USD)),
            _ => return Err(invalid("`tts_cap_usd` must be a number from 0 to 50.")),
        },
    };
    c.execute(
        "INSERT OR IGNORE INTO phone_settings(phone) VALUES(?1)",
        [&pid],
    )?;
    if let Some(s) = v["speak"].as_str() {
        c.execute(
            "UPDATE phone_settings SET speak=?2 WHERE phone=?1",
            params![pid, s],
        )?;
    }
    if let Some(b) = v["swiss_german"].as_bool() {
        c.execute(
            "UPDATE phone_settings SET swiss_german=?2 WHERE phone=?1",
            params![pid, b],
        )?;
    }
    if let Some(n) = tts_cap {
        c.execute(
            "UPDATE phone_settings SET tts_cap_usd=?2 WHERE phone=?1",
            params![pid, n],
        )?;
    }
    if let Some(m) = mute_all {
        match m {
            Some(u) => c.execute(
                "INSERT INTO phone_mute_all(phone,until) VALUES(?1,?2) ON CONFLICT(phone) DO UPDATE SET until=?2",
                params![pid, u],
            )?,
            None => c.execute("DELETE FROM phone_mute_all WHERE phone=?1", [&pid])?,
        };
    }
    if let Some(caps) = &caps {
        // its workspaces hear it with their next refresh (the phone's `msg` in their phone list)
        // (only on a change: the app says it on every start)
        if crate::msgv2::caps(&c, &pid).as_ref() != Some(caps) {
            crate::msgv2::set_caps(&c, &pid, caps)?;
            store::bump_and_hint(&c, &app.key, &store::phone_workspaces(&c, &pid))?;
            app.notify.notify_waiters();
        }
    }
    Ok(Json(settings_json(&c, &pid)))
}

/// A `muted_until` / `mute_all_until` value: a future UTC time, `"forever"`, or off (`null`, a past time).
fn mute_until(v: &Value) -> Res<Option<i64>> {
    Ok(match v {
        Value::String(s) if s == "forever" => Some(store::MUTE_FOREVER),
        Value::String(s) => {
            let t = time::OffsetDateTime::parse(s, &time::format_description::well_known::Rfc3339)
                .map_err(|_| {
                    invalid("A mute time must be a UTC time like 2026-11-06T22:00:00Z.")
                })?;
            Some(t.unix_timestamp()).filter(|t| *t > now())
        }
        _ => None,
    })
}

/// Most active group mutes one phone may hold.
const MAX_GROUP_MUTES: usize = 100;

/// `PATCH /v1/phone/groups/<host ws>/<grp id>`: mute or unmute one group for this phone (no push while muted).
async fn patch_group(
    State(app): State<AppState>,
    h: HeaderMap,
    axum::extract::Path((host, gid)): axum::extract::Path<(String, String)>,
    body: Bytes,
) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let (pid, _, ws) = auth::phone(&c, &h)?;
    let v = parse_body(&body)?;
    check("group_mute_request", &v)?;
    if !valid_group_id(&gid) {
        return Err(invalid("Not a group id."));
    }
    let until = mute_until(&v["muted_until"])?;
    // Unmuting is allowed for any host (also one that left the list); muting needs a host on the list.
    if until.is_some() && !ws.contains(&host) {
        return Err(not_found("Not found."));
    }
    store::purge_group_mutes(&c, &pid);
    match until {
        Some(u) => {
            let known = !store::group_muted_until(&c, &pid, &host, &gid).is_null();
            if !known && store::group_mutes(&c, &pid).len() >= MAX_GROUP_MUTES {
                return Err(invalid("Too many muted groups (at most 100)."));
            }
            c.execute(
                "INSERT INTO phone_group_mutes(phone,host,grp,until) VALUES(?1,?2,?3,?4) ON CONFLICT(phone,host,grp) DO UPDATE SET until=?4",
                params![pid, host, gid, u],
            )?
        }
        None => c.execute(
            "DELETE FROM phone_group_mutes WHERE phone=?1 AND host=?2 AND grp=?3",
            params![pid, host, gid],
        )?,
    };
    Ok(Json(
        json!({"host": host, "id": gid, "muted_until": store::group_muted_until(&c, &pid, &host, &gid)}),
    ))
}

/// `grp_t_` + 6..16 lowercase letters or digits (chat-groups.schema.json).
fn valid_group_id(id: &str) -> bool {
    id.strip_prefix("grp_t_").is_some_and(|r| {
        (6..=16).contains(&r.len())
            && r.bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
    })
}

/// `PATCH /v1/phone/workspaces/<ws>`: mute or unmute a workspace for this phone (no push while muted).
/// ORCH-4525: `hidden` hides it from (or shows it in) the lists of the phone's PERSON, on every device. Only the
/// fields sent change.
async fn patch_workspace(
    State(app): State<AppState>,
    h: HeaderMap,
    axum::extract::Path(wsid): axum::extract::Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let (pid, _, ws) = auth::phone(&c, &h)?;
    if !ws.contains(&wsid) {
        return Err(not_found("No such workspace."));
    }
    check("workspace_patch_request", &v)?;
    // both are read before anything is written: a bad field changes nothing
    let mute = match v.get("muted_until") {
        Some(m) => Some(mute_until(m)?),
        None => None,
    };
    let tx = c.unchecked_transaction()?;
    if let Some(hidden) = v["hidden"].as_bool() {
        let person = phone_person(&tx, &pid)?.ok_or_else(|| not_found("No such workspace."))?;
        if !crate::places::set_hidden(&tx, &person, &wsid, hidden)? {
            return Err(not_found("No such workspace."));
        }
    }
    match mute {
        Some(Some(u)) => {
            tx.execute(
                "INSERT INTO phone_mutes(phone,ws,until) VALUES(?1,?2,?3) ON CONFLICT(phone,ws) DO UPDATE SET until=?3",
                params![pid, wsid, u],
            )?;
        }
        Some(None) => {
            tx.execute(
                "DELETE FROM phone_mutes WHERE phone=?1 AND ws=?2",
                params![pid, wsid],
            )?;
        }
        None => {}
    }
    tx.commit()?;
    let mut card = c.query_row(
        &format!("SELECT {} FROM workspaces WHERE id=?1", store::WS_CARD_COLS),
        [&wsid],
        store::ws_card,
    )?;
    crate::look::add_to(&c, &mut card, false);
    card["open_questions"] = open_questions(&c, &pid, &ws)?
        .iter()
        .filter(|m| m.from == wsid)
        .count()
        .into();
    card["muted_until"] = store::muted_until(&c, &pid, &wsid);
    card["can"] = store::phone_can(&c, &pid, &wsid);
    card["ticket_search"] = store::answers(&c, &wsid, "find").into();
    card["hidden"] = match phone_person(&c, &pid)? {
        Some(p) => crate::places::hidden_of(&c, &p)?.contains(&wsid),
        None => false,
    }
    .into();
    Ok(Json(card))
}

/// `DELETE /v1/phone/workspaces/<ws>`: drop the workspace from this phone's list.
async fn delete_workspace(
    State(app): State<AppState>,
    h: HeaderMap,
    axum::extract::Path(wsid): axum::extract::Path<String>,
) -> Res<StatusCode> {
    let c = app.db.lock().unwrap();
    let (pid, _, ws) = auth::phone(&c, &h)?;
    if !ws.contains(&wsid) {
        return Err(not_found("No such workspace."));
    }
    drop_from_list(&c, &app.key, &pid, &ws, &wsid)?;
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

/// `DELETE /v1/phones/<ph_id>` (workspace auth, ORCH-1162): the calling workspace takes itself off that phone's
/// list, exactly as if the phone dropped it or the admin unticked it. Used when the owner cuts a lost phone or
/// removes its person in the workspace: from then on every phone read (questions, messages, updates, files,
/// speech) is filtered by the list at read time, so the phone sees nothing more of this workspace, old messages
/// included. It only ever takes access away; the drop stays whatever the person's rights say (ORCH-4504) until the
/// phone is removed and paired again. A phone that is
/// unknown or does not have this workspace on its list answers the same `404`, so no phone id is confirmed.
pub async fn workspace_drops_phone(
    State(app): State<AppState>,
    h: HeaderMap,
    axum::extract::Path(pid): axum::extract::Path<String>,
) -> Res<StatusCode> {
    let c = app.db.lock().unwrap();
    let me = auth::workspace(&c, &h)?;
    let ws: Option<String> = c
        .query_row("SELECT workspaces FROM phones WHERE id=?1", [&pid], |r| {
            r.get(0)
        })
        .optional()?;
    let ws = ws.map(|w| store::parse_ws_list(&w)).unwrap_or_default();
    if !ws.contains(&me) {
        return Err(not_found("No such phone."));
    }
    drop_from_list(&c, &app.key, &pid, &ws, &me)?;
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

/// Take `wsid` off phone `pid`'s list (its mutes go too) and tell the workspace to refresh its phone list.
fn drop_from_list(
    c: &rusqlite::Connection,
    key: &crate::crypto::Key,
    pid: &str,
    ws: &[String],
    wsid: &str,
) -> Res<()> {
    let rest: Vec<&String> = ws.iter().filter(|w| *w != wsid).collect();
    c.execute(
        "UPDATE phones SET workspaces=?2 WHERE id=?1",
        params![pid, serde_json::to_string(&rest).unwrap_or("[]".into())],
    )?;
    c.execute(
        "DELETE FROM phone_mutes WHERE phone=?1 AND ws=?2",
        params![pid, wsid],
    )?;
    store::forget_group_mutes_of(c, pid, wsid);
    // ORCH-4504: the list follows the person's rights; the drop stays until the phone is removed
    c.execute(
        "INSERT OR IGNORE INTO phone_drops(phone, ws) VALUES(?1, ?2)",
        params![pid, wsid],
    )?;
    // The workspace can no longer reach this phone: it refreshes its phone list.
    store::bump_and_hint(c, key, &[wsid.to_string()])?;
    Ok(())
}

/// Redeem calls allowed per phone and minute.
const REDEEM_PER_MINUTE: u32 = 10;

/// ORCH-4504: a phone code made before phones belonged to a person.
const OLD_PHONE_CODE: &str =
    "This phone code is from before an update. Ask your relay admin for a new one.";

/// `POST /v1/phone/invitations/redeem`: a phone code scanned by a phone that is already paired. A phone reaches
/// what its person may (ORCH-4504), so a code for its own person only is spent; it adds nothing.
async fn redeem(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let (pid, _, ws) = auth::phone(&c, &h)?;
    {
        let t = now();
        let mut m = app.redeem_rate.lock().unwrap();
        let e = m.entry(pid.clone()).or_insert((t, 0));
        if t - e.0 >= 60 {
            *e = (t, 0);
        }
        e.1 += 1;
        if e.1 > REDEEM_PER_MINUTE {
            return Err(ApiError {
                status: StatusCode::TOO_MANY_REQUESTS,
                code: "rate_limited",
                message: "Too many tries. Try again in a minute.".into(),
            });
        }
    }
    let code = v["code"]
        .as_str()
        .filter(|c| c.starts_with("pc_"))
        .ok_or_else(|| invalid("`code` is the code from the invitation link (pc_…)."))?;
    let row: Option<(String, i64, bool)> = c
        .query_row(
            "SELECT phone_id,expires_at,used FROM pair_codes WHERE hash=?1",
            [token_hash(code)],
            |r| Ok((r.get(0)?, r.get(1)?, r.get::<_, i64>(2)? != 0)),
        )
        .optional()?;
    let Some((inv, exp, used)) = row else {
        return Err(not_found("No such invitation."));
    };
    if used || exp < now() {
        return Err(gone("This invitation was already used or has expired."));
    }
    // The invitation is the unpaired phone entry the admin made. A paired phone is not an invitation.
    // Only an invitation of the same kind: a browser's invitation never adds workspaces to a phone, nor back.
    let inv_row: Option<(Option<String>, Option<String>)> = c
        .query_row(
            "SELECT i.person_id, me.person_id FROM phones i, phones me WHERE i.id=?1 AND i.token_hash IS NULL \
             AND me.id=?2 AND i.kind=me.kind",
            [&inv, &pid],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let Some((inv_person, my_person)) = inv_row.filter(|_| inv != pid) else {
        return Err(gone("This invitation was already used or has expired."));
    };
    // ORCH-4504: a phone reaches what its person may. A code for the person this phone belongs to adds nothing;
    // another person's code is refused.
    let Some(inv_person) = inv_person else {
        return Err(gone(OLD_PHONE_CODE));
    };
    if my_person.as_deref() != Some(inv_person.as_str()) {
        return Err(forbidden(
            "This phone code is for someone else. Ask your relay admin for a code for you.",
        ));
    }
    let tx = c.unchecked_transaction()?;
    c.execute(
        "DELETE FROM phones WHERE id=?1 AND token_hash IS NULL",
        [&inv],
    )?;
    c.execute(
        "UPDATE pair_codes SET used=1 WHERE hash=?1",
        [token_hash(code)],
    )?;
    crate::webapp::sync(&c, &app.key)?;
    let list = store::phone_workspaces(&c, &pid);
    // workspaces new on the list start without old mutes
    for w in list.iter().filter(|w| !ws.contains(w)) {
        store::forget_group_mutes_of(&c, &pid, w);
        c.execute(
            "DELETE FROM phone_mutes WHERE phone=?1 AND ws=?2",
            params![pid, w],
        )?;
    }
    tx.commit()?;
    app.notify.notify_waiters();
    let out: Vec<Value> = list
        .iter()
        .filter_map(|w| store::ws_name(&c, w).map(|n| json!({"id": w, "name": n})))
        .collect();
    Ok(Json(json!({"workspaces": out})))
}

async fn signout(State(app): State<AppState>, h: HeaderMap) -> Res<StatusCode> {
    let c = app.db.lock().unwrap();
    let (pid, _, ws) = auth::phone(&c, &h)?;
    c.execute(
        "UPDATE phones SET token_hash=NULL, apns_token=NULL WHERE id=?1",
        [&pid],
    )?;
    store::forget_phone_mutes(&c, &pid);
    crate::news::forget(&c, &pid)?;
    // Its workspaces no longer list this phone.
    store::bump_and_hint(&c, &app.key, &ws)?;
    // the hint reaches a waiting inbox at once, and this device's live stream ends now
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

/// Push a new question or text to the phones it is for: every phone that may reach the sending workspace
/// (`to: phones`) or that one phone (`to: ph_…`). Question pushes carry `message_id` (tap opens the question);
/// text pushes carry `type: "text"` and `text_id` instead.
pub async fn push_message(app: &AppState, q: &Value) {
    let to = q["to"].as_str().unwrap_or("").to_string();
    let from = q["from"].as_str().unwrap_or("").to_string();
    let is_text = q["type"] == "text";
    if q["body"].get("proposal_result").is_some()
        || q["body"].get("review_result").is_some()
        || q["body"].get("taken_back").is_some()
    {
        return;
    }
    // The person's own text (`body.by: "you"`, e.g. written in the dashboard Chat) is stored for the phone but
    // never pushed to it (ORCH-1811): nobody needs a notification for what they just wrote.
    if is_text && q["body"]["by"] == "you" {
        return;
    }
    // Work updates: only result / question / failure / stopped are pushed. ack, working and note stay quiet
    // and do not use up the text budget.
    let update = &q["body"]["update"];
    // ORCH-5921: the helper's new lines in a ticket whose news are on (news.rs), one push per person
    let news = &q["news"];
    if is_text
        && update.is_object()
        && !matches!(
            update["kind"].as_str(),
            Some("result" | "question" | "failure" | "stopped")
        )
    {
        return;
    }
    let once = OncePerReview::of(app, q, &from);
    let targets: Vec<(bool, String)> = {
        let c = app.db.lock().unwrap();
        let mut st = match c.prepare(
            "SELECT sandbox,apns_token,workspaces,id FROM phones WHERE apns_token IS NOT NULL AND token_hash IS NOT NULL",
        ) {
            Ok(s) => s,
            Err(_) => return,
        };
        let rows = st
            .query_map([], |r| {
                Ok((
                    r.get::<_, i64>(0)? != 0,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                ))
            })
            .map(|r| r.flatten().collect::<Vec<_>>())
            .unwrap_or_default();
        let mut budget = app.push_budget.lock().unwrap();
        rows.into_iter()
            .filter(|(_, _, w, id)| {
                store::parse_ws_list(w).contains(&from) && (to == "phones" || &to == id)
            })
            // Muted: no push for anything from that workspace (stored and listed as usual).
            .filter(|(.., id)| !store::push_muted(&c, id, &from, &q["body"]))
            // ORCH-5921: only what needs the person rings, and the tickets they wrote in or started on a phone
            .filter(|(.., id)| crate::news::rings(&c, id, q))
            // L2: texts are always stored; only the push is skipped when the budget is used up.
            .filter(|(.., id)| {
                !is_text
                    || budget
                        .entry(budget_key(&from, id, q))
                        .or_default()
                        .allow(crate::util::now())
            })
            .filter(|(.., id)| once.push(id))
            .map(|(s, t, ..)| (s, t))
            .collect()
    };
    let mut web = web_targets(app, &to, &from, q, is_text);
    web.retain(|(id, _)| once.push(id));
    if targets.is_empty() && web.is_empty() {
        return;
    }
    let name = {
        let c = app.db.lock().unwrap();
        store::ws_name(&c, q["from"].as_str().unwrap_or("")).unwrap_or_default()
    };
    let body_text = q["body"]["text"].as_str().unwrap_or("");
    let text = match update["title"].as_str() {
        Some(t) if is_text => format!("{t}: {}", body_text.lines().next().unwrap_or("")),
        _ => body_text.to_string(),
    };
    // "DM1-12 · title": the ticket's display key first when the workspace sent one
    let key = crate::rules::ticket_key(&q["key"]);
    let text: String = match key {
        Some(k) => format!("{k} · {text}"),
        None => text,
    };
    // ORCH-4413: "World Trip 2027 · DM1-12 · title": a question of a Space ticket starts with the Space's name
    let text: String = match crate::rules::space_name(&q["body"]) {
        Some(s) if q["type"] == "question" => {
            format!("{} · {text}", crate::rules::push_space_name(s))
        }
        _ => text,
    };
    // ORCH-3692: a link in a text to the person's own phone is whole (A1, with its view token or file key);
    // Apple and the lock screen get only the word "link"
    let text: String = push_words(&text).chars().take(120).collect();
    let mut payload = json!({"aps": {"alert": {"title": name, "body": text}, "sound": "default"},
        "workspace": q["from"]});
    if q["ticket"].is_string() {
        payload["ticket"] = q["ticket"].clone();
        payload["key"] = key.map(Value::from).unwrap_or(Value::Null);
    }
    if q["type"] == "question" {
        payload["message_id"] = q["id"].clone();
    } else {
        payload["type"] = "text".into();
        payload["text_id"] = q["id"].clone();
    }
    // ORCH-5921: all news of one ticket are one notification (its collapse id is made from the ticket); it sounds
    // for the first one, and the ones that come before the person has looked only replace it
    if news.is_object() || crate::news::is_done(q) {
        payload["news"] = news["new"].as_i64().unwrap_or(1).into();
        if news["rings"] == false {
            payload["aps"].as_object_mut().map(|a| a.remove("sound"));
            payload["aps"]["interruption-level"] = "passive".into();
        }
    }
    add_signed(&mut payload, q);
    let plain = crate::webpush::payload_from_apns(&payload);
    futures_util::join!(
        send_pushes(app, targets, &payload),
        crate::webpush::send_all(app, web, &plain, q["type"] == "question"),
    );
}

/// How long a pushed result text stands for the review question of the same ticket (seconds). The workspace sends
/// both in one pass; a slow pass takes a minute or two.
const RESULT_PUSH_HOLDS: i64 = 600;

/// One ticket in Review, one notification (relay-api.md "Push"): the workspace sends "Ready for your review" and
/// then the review question. Where the text was pushed the question is silent; where it was not (text budget,
/// mute) the question is the notification.
struct OncePerReview<'a> {
    app: &'a AppState,
    /// "workspace|ticket" of a result text or a review question; `None` = any other message: always pushed
    about: Option<String>,
    is_text: bool,
}

impl<'a> OncePerReview<'a> {
    fn of(app: &'a AppState, q: &Value, from: &str) -> Self {
        let is_text = q["type"] == "text";
        let one_of_both = if is_text {
            q["body"]["update"]["kind"] == "result"
        } else {
            q["body"]["review"] == true
        };
        let about = q["ticket"]
            .as_str()
            .filter(|_| one_of_both)
            .map(|t| format!("{from}|{t}"));
        OncePerReview {
            app,
            about,
            is_text,
        }
    }

    /// Is this device pushed to? A result text is, and is remembered; a review question only without one before it.
    fn push(&self, device: &str) -> bool {
        let Some(about) = &self.about else {
            return true;
        };
        let now = crate::util::now();
        let mut m = self.app.result_pushes.lock().unwrap();
        m.retain(|_, at| now - *at < RESULT_PUSH_HOLDS);
        let key = format!("{about}|{device}");
        if self.is_text {
            m.insert(key, now);
            return true;
        }
        m.remove(&key).is_none()
    }
}

/// Which text budget a text counts on: a finished ticket (`update.kind` = `result`) has one of its own per
/// workspace and device, so a run of "Done" texts never silences a text that waits for the person (ORCH-5808).
/// The helper's lines count per ticket, so one busy ticket never silences another (ORCH-5921).
fn budget_key(from: &str, device: &str, q: &Value) -> String {
    if q["news"].is_object() {
        return format!("{from}|{device}|{}", q["ticket"].as_str().unwrap_or(""));
    }
    if q["body"]["update"]["kind"] == "result" {
        return format!("{from}|{device}|result");
    }
    format!("{from}|{device}")
}

/// The web app's browsers a push goes to (ORCH-4142): the same rules as for phones (reach, `to`, mute, the text
/// budget), for every browser that turned notifications on.
fn web_targets(
    app: &AppState,
    to: &str,
    from: &str,
    q: &Value,
    is_text: bool,
) -> Vec<(String, crate::webpush::Sub)> {
    let c = app.db.lock().unwrap();
    // only a browser with a live session that is not on a shared computer: one whose session ran out (or ended
    // by an admin Reset) is not reached until it signs in again, even while its row waits for the idle sweep
    let Ok(mut st) = c.prepare(
        "SELECT d.id,d.workspaces,d.web_push FROM phones d WHERE d.kind='web' AND d.web_push IS NOT NULL
         AND EXISTS (SELECT 1 FROM web_sessions s JOIN people p ON p.id=s.person
            WHERE s.device=d.id AND s.gen=p.gen AND s.created_at>?1 AND s.last_used>?2)
         AND NOT EXISTS (SELECT 1 FROM web_sessions s WHERE s.device=d.id AND s.shared=1)",
    ) else {
        return vec![];
    };
    let t = crate::util::now();
    let rows: Vec<(String, String, String)> = st
        .query_map(
            rusqlite::params![
                t - crate::webapp::SESSION_MAX,
                t - crate::webapp::SESSION_IDLE
            ],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .map(|r| r.flatten().collect())
        .unwrap_or_default();
    let mut budget = app.push_budget.lock().unwrap();
    rows.into_iter()
        .filter(|(id, w, _)| {
            store::parse_ws_list(w).iter().any(|x| x == from) && (to == "phones" || to == id)
        })
        .filter(|(id, ..)| !store::push_muted(&c, id, from, &q["body"]))
        .filter(|(id, ..)| crate::news::rings(&c, id, q))
        .filter(|(id, ..)| {
            !is_text
                || budget
                    .entry(budget_key(from, id, q))
                    .or_default()
                    .allow(crate::util::now())
        })
        .filter_map(|(id, _, s)| crate::webpush::open_sub(&app.key, &id, &s).map(|sub| (id, sub)))
        .collect()
}

/// The words of a push (ORCH-3692, contracts/vectors/push-text-v1.json): every `http://` or `https://` link
/// reads "link" (sentence marks after it stay); an app view token or file key left outside a link, in any
/// spelling (case, percent-encoded), leaves only "New message". A text to the person's own
/// phones carries whole links (A1, ORCH-3539) with their view token or file key; none of it goes to Apple.
pub fn push_words(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(i) = link_start(rest) {
        out.push_str(&rest[..i]);
        let tail = &rest[i..];
        let link = &tail[..link_len(tail)];
        out.push_str("link");
        rest = &tail[link.len()..];
    }
    out.push_str(rest);
    // a token or file key outside a link, in any spelling (the workspace's scan refuses one; the push never
    // relies on it): no words at all, never a partial cut that could leave part of it
    if holds_secret_mark(&out) {
        return "New message".into();
    }
    out
}

/// Does `s` name an app view token or a file key in any spelling: any (ASCII) case, any `%XX` escape decoded
/// again and again (`%2523k%253D`, `%61pv_`)? Still changing after 8 rounds of decoding counts as a mark (fail closed).
/// The one check for the push and for the text read aloud (`speech::spoken_text`, ORCH-5472).
pub(crate) fn holds_secret_mark(s: &str) -> bool {
    let mut t = s.as_bytes().to_vec();
    for round in 0..=8 {
        let low = t.to_ascii_lowercase();
        if contains(&low, b"#k=") || contains(&low, b"apv_") {
            return true;
        }
        let u = percent_decoded(&t);
        if u == t {
            return false;
        }
        if round == 8 {
            return true;
        }
        t = u;
    }
    true
}

fn contains(hay: &[u8], needle: &[u8]) -> bool {
    hay.windows(needle.len()).any(|w| w == needle)
}

/// `b` with every `%XX` (two hex digits) written as its byte, one round.
fn percent_decoded(b: &[u8]) -> Vec<u8> {
    let hex = |c: u8| (c as char).to_digit(16).map(|d| d as u8);
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' && i + 2 < b.len() {
            if let (Some(h), Some(l)) = (hex(b[i + 1]), hex(b[i + 2])) {
                out.push(h * 16 + l);
                i += 3;
                continue;
            }
        }
        out.push(b[i]);
        i += 1;
    }
    out
}

/// Where the next `http://` or `https://` link starts (any case). It stops at the first one and copies nothing, so
/// going from link to link reads a text once, however many links it holds.
fn link_start(s: &str) -> Option<usize> {
    let b = s.as_bytes();
    let at = |i: usize, p: &[u8]| {
        b.get(i..i + p.len())
            .is_some_and(|x| x.eq_ignore_ascii_case(p))
    };
    (0..b.len()).find(|&i| at(i, b"http://") || at(i, b"https://"))
}

/// The marks that end a sentence or close a bracket or quote around a link; they stay after "link".
const LINK_END_MARKS: [char; 12] = ['.', ',', ';', ':', '!', '?', ')', ']', '>', '"', '\'', '`'];

/// The length of the link at the start of `s`: up to the next space (a quote mark inside a link never ends it
/// early: fail closed), without the marks that end it, never shorter than its `http://`.
fn link_len(s: &str) -> usize {
    let end = s.find(char::is_whitespace).unwrap_or(s.len());
    s[..end].trim_end_matches(LINK_END_MARKS).len().max(7)
}

/// May the workspace's envelope ride in a push (ORCH-3692)? It holds the whole signed message, and the phone
/// shows the words from it: no when any text in it has an app view token or a link with a query, a fragment,
/// a user part or a `~` capability address (where a view token, a file key `#k=` or a password sits), and no
/// when its message cannot be read. A plain link (a pull request address) keeps it.
pub fn envelope_may_ride(env: &Value) -> bool {
    envelope_bytes(env).is_some_and(|raw| message_may_ride(&raw))
}

/// The message bytes an envelope carries; none when they cannot be read.
pub fn envelope_bytes(env: &Value) -> Option<Vec<u8>> {
    env["signed"]
        .as_str()
        .and_then(crate::msgsig::b64url_decode_strict)
}

/// The message bytes an envelope carries may go to Apple (contracts/vectors/push-text-v1.json): JSON in which
/// no text holds a link secret.
pub fn message_may_ride(raw: &[u8]) -> bool {
    serde_json::from_slice::<Value>(raw).is_ok_and(|m| !holds_link_secret(&m))
}

fn holds_link_secret(v: &Value) -> bool {
    match v {
        Value::String(s) => text_holds_link_secret(s),
        Value::Array(a) => a.iter().any(holds_link_secret),
        Value::Object(o) => o
            .iter()
            .any(|(k, v)| text_holds_link_secret(k) || holds_link_secret(v)),
        _ => false,
    }
}

/// A text with an app view token or a file key `#k=` (any spelling, `holds_secret_mark`), or with a link
/// that has a query, a fragment, a user part or a `~` address (the marks that end a sentence do not count).
pub fn text_holds_link_secret(s: &str) -> bool {
    if holds_secret_mark(s) {
        return true;
    }
    let mut rest = s;
    while let Some(i) = link_start(rest) {
        let tail = &rest[i..];
        let n = link_len(tail);
        let after = tail[..n].split_once("://").map(|x| x.1).unwrap_or("");
        if after.contains(['?', '#', '@', '~']) {
            return true;
        }
        rest = &tail[n..];
    }
    false
}

/// APNs refuses an alert payload over 4 KB.
pub const PUSH_MAX_BYTES: usize = 4096;

/// Lets the phone check the push before it shows the text (ORCH-1296, design section 7): `mutable-content` starts
/// its notification extension, `msg_type` names the signed type of a text push, and the workspace's `envelope`
/// rides along unchanged when the payload stays within the APNs limit. Without it (unsigned, or too long) the phone
/// shows only "New message from <workspace>"; the text itself is always in the app.
pub fn add_signed(payload: &mut Value, q: &Value) {
    payload["aps"]["mutable-content"] = 1.into();
    if q["type"] != "question" {
        payload["msg_type"] = q["type"].clone();
    }
    // ORCH-3692: the envelope repeats the whole message; with a link that may hold a key it stays out
    if q["envelope"].is_object() && envelope_may_ride(&q["envelope"]) {
        payload["envelope"] = q["envelope"].clone();
        let fits = serde_json::to_vec(&*payload)
            .map(|b| b.len() <= PUSH_MAX_BYTES)
            .unwrap_or(false);
        if !fits {
            payload.as_object_mut().map(|o| o.remove("envelope"));
        }
    }
}

/// Send one payload to each (sandbox, device token), all phones at once (ORCH-3727: one slow phone never waits
/// for another); a dead token is forgotten.
pub async fn send_pushes(app: &AppState, targets: Vec<(bool, String)>, payload: &Value) {
    let sends = targets.into_iter().map(|(sandbox, token)| async move {
        if let Err(e) = app.pusher.send(sandbox, &token, payload).await {
            tracing::warn!("push failed: {}", e.message);
            if e.dead_token {
                let c = app.db.lock().unwrap();
                let _ = c.execute(
                    "UPDATE phones SET apns_token=NULL WHERE apns_token=?1",
                    [&token],
                );
            }
        }
    });
    futures_util::future::join_all(sends).await;
}

/// How long a send request waits for its pushes before it answers (ORCH-3727). The message is stored already;
/// a push still running then goes on by itself, so a stalled connection to Apple never holds up the reply.
pub const PUSH_WAIT: std::time::Duration = std::time::Duration::from_millis(500);

/// `push_message` for a send request: started on its own task, waited for at most `PUSH_WAIT`.
pub async fn push_soon(app: &AppState, q: &Value) {
    let (app, q) = (app.clone(), q.clone());
    let out = app.push_out();
    let task = tokio::spawn(async move {
        let _out = out;
        push_message(&app, &q).await
    });
    let _ = tokio::time::timeout(PUSH_WAIT, task).await;
}

/// `GET /v1/phone/speech/<message_id>`: the text read aloud as mp3 (see `speech::generate`).
async fn speech(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
    axum::extract::Path(id): axum::extract::Path<String>,
) -> Res<axum::response::Response> {
    use axum::response::IntoResponse;
    let (pid, ws, settings) = {
        let c = app.db.lock().unwrap();
        let (pid, _, ws) = auth::phone(&c, &h)?;
        // a browser of the web app also has a limit per device (ORCH-4143); the month's limit is the person's
        if crate::webapp::vouched_device(&h).is_some()
            && !crate::speech::web_rate_ok(&pid, crate::util::now())
        {
            return Err(crate::speech::web_rate_limited());
        }
        let s = crate::speech::Settings::of(&c, &pid);
        (pid, ws, s)
    };
    let mp3 = crate::speech::generate(
        &app,
        &pid,
        &ws,
        &settings,
        &id,
        q.get("lang").map(String::as_str),
    )
    .await?;
    Ok(([(axum::http::header::CONTENT_TYPE, "audio/mpeg")], mp3).into_response())
}
