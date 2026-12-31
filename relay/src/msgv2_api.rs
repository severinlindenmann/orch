//! `POST /v1/phone/messages`: a phone sends one orch.msg/2 message (message-standard.md §5.7): a message, an
//! answer, a decision, a read mark, or the commands New chat (`open_chat`), make a ticket and Start a ticket, to a
//! workspace on its list, or a Take back of an Always that workspace told it about (`state` `grant`). The workspace runs a command only with a grant for this phone, else it asks its person
//! (Allow this phone once / always / No). The relay sets `via` and the person from the sign-in.
//! The older, unsigned route: only for a device that has no key (paired before keys). A device with a key is
//! refused here and writes with its envelope to `POST /v1/feed/messages` (ORCH-3140).
use crate::api::parse_body;
use crate::auth;
use crate::error::*;
use crate::msgv2::{self, Out};
use crate::state::AppState;
use crate::store;
use crate::util::*;
use axum::body::Bytes;
use axum::extract::State;
use axum::http::{HeaderMap, StatusCode};
use axum::Json;
use rusqlite::{params, OptionalExtension};
use serde_json::{json, Value};

/// The phone's own retry id of an answer or decision (§3.1): required there, kept on every retry.
fn client_id(m: &Value) -> Option<&str> {
    ["answer", "decision"]
        .iter()
        .find_map(|p| m[*p]["client_id"].as_str())
}

pub async fn phone_send(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let msg = parse_body(&body)?;
    let id = msg["id"].as_str().unwrap_or("").to_string();
    let to = msg["to"].as_str().unwrap_or("").to_string();
    {
        let c = app.db.lock().unwrap();
        let (pid, _, _) = auth::phone(&c, &h)?;
        // a device that registered a key at pairing sends every write with its envelope (POST /v1/feed/messages,
        // §12.5): its token alone posts nothing here. Only a device paired before keys still uses this route
        // (ORCH-3140).
        if crate::phonekeys::raw_key(&c, &pid).is_some() {
            return Err(not_allowed(
                "This device has a key: send it with its envelope to POST /v1/feed/messages (update the orch app).",
            ));
        }
        // with the relay's envelopes-only switch on (phonegate.rs), a phone message needs an envelope; a v2
        // message cannot carry one yet, so none is taken then
        if crate::signgate::envelope_required(&c)? {
            return Err(not_allowed(
                "This relay takes only messages with an envelope; send it as a text (POST /v1/phone/send).",
            ));
        }
        if msg["schema"] != msgv2::SCHEMA_V2 {
            return Err(invalid(
                "Send an orch.msg/2 message here (texts: POST /v1/phone/send).",
            ));
        }
        if msg["from"].as_str() != Some(&pid) {
            return Err(forbidden("`from` must be this phone."));
        }
        let kind = msg["kind"].as_str().unwrap_or("");
        let sub = msg["subtype"].as_str().unwrap_or("");
        let ok_kind = match kind {
            "message" | "command" => true,
            // a read mark, or a Take back of an Always (the workspace keeps the grant and decides, ORCH-2622)
            "state" => sub == "read" || sub == "grant",
            _ => false,
        };
        if !ok_kind {
            return Err(not_allowed(
                "A phone sends messages, answers, decisions, read marks, commands and a Take back.",
            ));
        }
        let is_settle = kind == "message" && (sub == "answer" || sub == "decision");
        let cid = client_id(&msg).map(str::to_string);
        if is_settle && cid.is_none() {
            return Err(invalid(
                "An answer or decision from a phone needs its client_id.",
            ));
        }
        if is_settle {
            crate::webapp::check_step_up(&c, &app.key, &pid, &msg)?;
        }
        let digest = sha256_hex(&serde_json::to_vec(&msg).unwrap());
        // the same client_id again: identical = duplicate, anything else = conflict (the relay compares, §3.1)
        if let Some(cid) = &cid {
            let old: Option<(String, String)> = c
                .query_row(
                    "SELECT p.msg_id, m.digest FROM phone_client_ids p JOIN messages m ON m.id=p.msg_id
                     WHERE p.phone=?1 AND p.client_id=?2",
                    params![pid, cid],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )
                .optional()?;
            if let Some((old_id, d)) = old {
                if d == digest {
                    return Ok((
                        StatusCode::OK,
                        Json(json!({"id": old_id, "client_id": cid, "duplicate": true})),
                    ));
                }
                return Err(conflict(
                    "This client_id was already used for another answer.",
                ));
            }
        }
        // the same command id again (a retry, a second tap): one command only (§6.4)
        let old: Option<(String, String)> = c
            .query_row(
                "SELECT digest,from_addr FROM messages WHERE id=?1",
                [&id],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?;
        // ORCH-3731: an id another sender used is said only after this message passed its own checks below, so a
        // phone cannot probe which message ids exist
        let taken = match old {
            Some((d, f)) if f == pid => {
                if d == digest {
                    return Ok((StatusCode::OK, Json(json!({"id": id, "duplicate": true}))));
                }
                return Err(conflict(
                    "This message id was already used for another message.",
                ));
            }
            Some(_) => true,
            None => false,
        };
        // the person is named by the phone's id, never by the name the phone picked at pairing: a receiver lists
        // which phones may decide for it (as a v1 answer with an envelope names it)
        // `verified: false`: the phone is known by its token only, no envelope (a v1 answer with one is told apart)
        let via = json!({"by": "phone", "person": format!("human:{pid}"), "verified": false});
        let m = match msgv2::accept(&c, &app.key, &pid, msg, via)? {
            Out::V2(m) => m,
            Out::V1(_) => {
                let ws = store::ws_name(&c, &to).unwrap_or_else(|| "That workspace".into());
                return Err(needs_update(format!(
                    "{ws} needs an update for this. A text still works (POST /v1/phone/send)."
                )));
            }
        };
        if taken {
            return Err(conflict(
                "This message id was already used for another message.",
            ));
        }
        let tx = c.unchecked_transaction()?;
        store::insert_message(&tx, &app.key, &msgv2::storage_row(&m), &digest)?;
        crate::feed::after_old_store(&tx, &app.key, &m)?;
        crate::news::kept(crate::news::own_line(&tx, &pid, &m));
        if let Some(cid) = &cid {
            tx.execute(
                "INSERT INTO phone_client_ids(phone,client_id,msg_id) VALUES(?1,?2,?3)",
                params![pid, cid, id],
            )?;
        }
        tx.commit()?;
    }
    app.notify.notify_waiters();
    Ok((StatusCode::CREATED, Json(json!({"id": id}))))
}
