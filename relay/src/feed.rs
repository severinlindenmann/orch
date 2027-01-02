//! Relay fan-out routes (message-standard.md §12, relay-api.md "Relay fan-out"; ORCH-2829 S3, ORCH-2830 S4).
//!
//! - **Store once** (§12.2): each message is one `messages` row. Who reads it is an index (`fan_rows`: one line per
//!   workspace it reaches, with three flags: that workspace's inbox, its devices, its subscribers), never a copy
//!   of the payload. A device feed and a workspace inbox are read views over it, filtered at read time.
//! - **Addressing** (§12.1): a workspace sends to `person`, a registered group chat (`PUT /v1/chats/<chat>`, D6) or
//!   a workspace (the old path, indexed too so the devices see command cards and device writes).
//! - **Relay-written state** (§12.3, D1): a device's signed answer or decision is checked and settled at once with
//!   compare-and-set on `item_state` (first wins), the relay writes a `state` `item` from the item's owner with the
//!   envelope field `relay`, and the signed write goes to the owner's inbox for its re-check. The owner's later
//!   state with a higher `rev` overrides; nothing moves backward (§12.4).
//! - **Read marks** (§12.6): one per (reader, chat), the reader from the sign-in, highest wins, never past the
//!   chat's last `seq`.
//!
//! Additive (§12.9): the v1 routes stay until the cut-over (ORCH-2836).
use crate::api::parse_body;
use crate::auth;
use crate::error::*;
use crate::fanout::{self, Fold, Settle};
use crate::msgsig;
use crate::msgv2::{self, Out, SCHEMA_V2};
use crate::state::AppState;
use crate::store::{self, msg_from_row, MSG_COLS};
use crate::util::*;
use axum::body::Bytes;
use axum::extract::{Path, Query, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::sse::{Event, KeepAlive, Sse};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post, put};
use axum::{Json, Router};
use futures_util::StreamExt;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::convert::Infallible;
use std::time::Duration;

/// The words a workspace reads in `serves` (relay-api.md "What the relay serves"): always [`fanout::SERVES`]
/// since the cut-over (S10, ORCH-2836); there is no switch.
pub fn serves(_c: &Connection) -> rusqlite::Result<Value> {
    Ok(json!(fanout::SERVES))
}

/// Open live streams per device (relay-api.md: at most 2, else `429 too_many_streams`).
pub const MAX_STREAMS: u32 = 2;

/// Forward-only, idempotent schema change: new tables and two added columns; nothing is dropped or rewritten.
/// Rows stored before it keep working through the old routes (read-only history for the new ones).
pub fn init(c: &Connection) -> rusqlite::Result<()> {
    for col in ["chat TEXT", "chat_seq INTEGER"] {
        crate::store::add_column(c, "messages", col)?;
    }
    c.execute_batch(
        "CREATE INDEX IF NOT EXISTS msg_chat ON messages(chat, chat_seq);
         CREATE TABLE IF NOT EXISTS fan_chats(id TEXT PRIMARY KEY, host TEXT NOT NULL, ticket TEXT NOT NULL,
            members TEXT NOT NULL, at INTEGER NOT NULL);
         CREATE TABLE IF NOT EXISTS fan_rows(seq INTEGER NOT NULL, ws TEXT NOT NULL, inbox INTEGER NOT NULL,
            dev INTEGER NOT NULL, sub INTEGER NOT NULL, acked_at INTEGER, PRIMARY KEY(seq, ws));
         CREATE INDEX IF NOT EXISTS fan_rows_ws ON fan_rows(ws, seq);
         CREATE TABLE IF NOT EXISTS item_state(item TEXT PRIMARY KEY, owner TEXT NOT NULL, value TEXT NOT NULL,
            rev INTEGER NOT NULL, place TEXT, by TEXT, at TEXT, by_relay INTEGER NOT NULL DEFAULT 0);
         CREATE TABLE IF NOT EXISTS read_marks(reader TEXT NOT NULL, chat TEXT NOT NULL, read_up_to INTEGER NOT NULL,
            at INTEGER NOT NULL, PRIMARY KEY(reader, chat));
         CREATE TABLE IF NOT EXISTS ticket_snaps(seq INTEGER PRIMARY KEY, ws TEXT NOT NULL, ticket TEXT NOT NULL,
            to_addr TEXT NOT NULL, rev INTEGER NOT NULL, light INTEGER NOT NULL);
         CREATE INDEX IF NOT EXISTS ticket_snaps_ws ON ticket_snaps(ws, ticket, to_addr, rev);",
    )
}

/// Index lines of purged messages go with them (the item state and read marks are kept: they are small and
/// a late write must still find the settled value).
pub fn purge(c: &Connection) -> rusqlite::Result<usize> {
    c.execute(
        "DELETE FROM ticket_snaps WHERE seq NOT IN (SELECT seq FROM messages)",
        [],
    )
    .and_then(|_| {
        c.execute(
            "DELETE FROM fan_rows WHERE seq NOT IN (SELECT seq FROM messages)",
            [],
        )
    })
    .inspect_err(|e| tracing::warn!("purge of the feed failed: {e}"))
}

/// Routes with workspace auth (public listener).
pub fn router() -> Router<AppState> {
    Router::new().route("/v1/chats/:chat", put(put_chat))
}

/// Device routes; merged under the same-origin rule of the phone API (api.rs).
pub fn device_router() -> Router<AppState> {
    Router::new()
        .route("/v1/feed", get(feed))
        .route("/v1/feed/live", get(live))
        .route("/v1/feed/messages", post(device_send))
}

fn err(status: StatusCode, code: &'static str, m: impl Into<String>) -> ApiError {
    ApiError {
        status,
        code,
        message: m.into(),
    }
}

fn s<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(Value::as_str).unwrap_or("")
}

// ---------- chats ----------

/// A registered group chat: `{host, members}`. Only members still connected with the host (talk both ways) count:
/// a rule taken away after the registration takes the member out at once.
pub fn chat(c: &Connection, id: &str) -> rusqlite::Result<Option<Value>> {
    let row: Option<(String, String)> = c
        .query_row(
            "SELECT host, members FROM fan_chats WHERE id=?1",
            [id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    Ok(row.map(|(h, m)| {
        let members: Vec<String> = serde_json::from_str::<Vec<String>>(&m)
            .unwrap_or_default()
            .into_iter()
            // ORCH-2798: an unlinked member is out too (nothing is stored for it), until it is linked again
            .filter(|w| *w == h || store::talk_both_ways(c, &h, w))
            .collect();
        json!({"host": h, "members": members})
    }))
}

/// Is `ws` in group chat `ch`?
fn member(ch: &Value, ws: &str) -> bool {
    ch["members"]
        .as_array()
        .is_some_and(|a| a.iter().any(|x| x == ws))
}

/// The workspace a message speaks for in a chat: its sender, or for a device's write the workspace it wrote to.
fn speaker(m: &Value) -> &str {
    if fanout::is_device(s(m, "from")) {
        s(m, "to")
    } else {
        s(m, "from")
    }
}

/// Does a device of workspace `ws` show stored message `id` (its index line there has the device flag)?
pub fn on_devices_of(c: &Connection, id: &str, ws: &str) -> bool {
    c.query_row(
        "SELECT EXISTS(SELECT 1 FROM fan_rows f JOIN messages m ON m.seq=f.seq WHERE m.id=?1 AND f.ws=?2 AND f.dev=1)",
        params![id, ws],
        |r| r.get(0),
    )
    .unwrap_or(false)
}

/// `PUT /v1/chats/<chat>`: the host tells the relay who is in its group chat (§12.1, D6). The same call again
/// replaces the list.
async fn put_chat(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let me = auth::workspace(&c, &h)?;
    let ticket = v["ticket"]
        .as_str()
        .filter(|t| t.starts_with("t_") && (3..=64).contains(&t.len()))
        .ok_or_else(|| invalid("`ticket` must be the ticket id (t_…)."))?;
    let not_host = || {
        err(
            StatusCode::FORBIDDEN,
            "not_host",
            "Only the ticket's workspace registers its chat.",
        )
    };
    if id != fanout::ms_chat_id(&me, ticket) {
        return Err(not_host()); // before the list is read: a stranger learns nothing about it
    }
    let members: Vec<String> = v["members"]
        .as_array()
        .ok_or_else(|| invalid("`members` must be a list of workspace ids."))?
        .iter()
        .map(|x| x.as_str().filter(|w| fanout::is_ws(w)).map(str::to_string))
        .collect::<Option<_>>()
        .ok_or_else(|| invalid("`members` must be a list of workspace ids."))?;
    // the rule itself is the one the shared vectors replay (tests/message_standard_fanout.rs)
    let mut talk = vec![];
    for w in members.iter().take(8).filter(|w| **w != me) {
        // talk both ways, and not unlinked (ORCH-2798): the same rule that keeps a member in the chat (`chat`)
        if store::ws_name(&c, w).is_some() && store::talk_both_ways(&c, &me, w) {
            talk.extend([format!("{me}>{w}"), format!("{w}>{me}")]);
        }
    }
    match fanout::ms_chat_register(&json!({"signed_in": me, "chat": id, "ticket": ticket,
        "members": members, "talk": talk}))
    {
        "ok" => {}
        "refused_members" => {
            return Err(invalid(
                "A chat has 2 to 8 members, each once, the host among them.",
            ))
        }
        "refused_pair" => {
            return Err(not_allowed(
                "Every member must be connected with you (talk both ways).",
            ))
        }
        _ => return Err(not_host()),
    }
    c.execute(
        "INSERT INTO fan_chats(id,host,ticket,members,at) VALUES(?1,?2,?3,?4,?5)
         ON CONFLICT(id) DO UPDATE SET members=?4, at=?5",
        params![
            id,
            me,
            ticket,
            serde_json::to_string(&members).unwrap(),
            now()
        ],
    )?;
    Ok(Json(json!({"chat": id, "host": me, "members": members})))
}

// ---------- the index ----------

/// The part of the relay's world one message needs: its chat, its item and the item's chat.
fn world_for(c: &Connection, key: &crate::crypto::Key, m: &Value) -> rusqlite::Result<Value> {
    let mut w = json!({"chats": {}, "items": {}});
    // a chat counts only for a sender inside it (a message naming someone else's chat reaches no one through it)
    let mut chats = vec![(s(m, "chat").to_string(), speaker(m).to_string())];
    if s(m, "kind") == "state" && s(m, "subtype") == "item" {
        let of = s(&m["state"], "of");
        if let Some(it) = msgv2::stored(c, key, of)? {
            chats.push((s(&it, "chat").to_string(), speaker(&it).to_string()));
            w["items"][of] = it;
        }
    }
    for (ch, who) in chats.into_iter().filter(|x| !x.0.is_empty()) {
        if let Some(v) = chat(c, &ch)?.filter(|v| member(v, &who)) {
            w["chats"][ch] = v;
        }
    }
    Ok(w)
}

/// Write the index lines of stored row `seq` (message `m` as it went in) and its chat columns. `as_person`: an old
/// path row to `phones` is read like one to `person` (until the cut-over). Inbox lines leave out the row's own
/// `to_addr`: the old inbox query already hands it there.
fn index(
    c: &Connection,
    key: &crate::crypto::Key,
    seq: i64,
    m: &Value,
    to_addr: &str,
) -> rusqlite::Result<()> {
    c.execute(
        "UPDATE messages SET chat=?2, chat_seq=?3 WHERE seq=?1",
        params![seq, m["chat"].as_str(), m["seq"].as_i64()],
    )?;
    let mut probe = m.clone();
    if to_addr == "phones" {
        probe["to"] = "person".into();
    }
    let t = match fanout::fanout_targets(&world_for(c, key, &probe)?, &probe) {
        Ok(t) => t,
        Err(e) => {
            tracing::debug!("no fan-out for {}: {e}", s(m, "id"));
            return Ok(());
        }
    };
    let all: std::collections::BTreeSet<&String> = t
        .inboxes
        .iter()
        .chain(&t.devices)
        .chain(&t.subscribers)
        .collect();
    for w in all {
        c.execute(
            "INSERT OR IGNORE INTO fan_rows(seq,ws,inbox,dev,sub) VALUES(?1,?2,?3,?4,?5)",
            params![
                seq,
                w,
                (t.inboxes.contains(w) && w != to_addr) as i64,
                t.devices.contains(w) as i64,
                t.subscribers.contains(w) as i64
            ],
        )?;
    }
    if !t.devices.is_empty() {
        newest_snapshot_only(c, seq, m)?;
        hide_old_finds(c, seq, m)?;
    }
    Ok(())
}

/// How long a device reads the answer to a phone's search (`state` `found`, ORCH-5923).
const FOUND_SECS: i64 = 600;

/// A search's answer is worth nothing after a few minutes: a new one takes the workspace's older ones out of the
/// devices' feed (`dev = 0`, as `newest_snapshot_only` does), so a phone that catches up reads no pile of them.
fn hide_old_finds(c: &Connection, seq: i64, m: &Value) -> rusqlite::Result<()> {
    if s(m, "kind") != "state" || s(m, "subtype") != "found" {
        return Ok(());
    }
    c.execute(
        "UPDATE fan_rows SET dev=0 WHERE dev=1 AND ws=?1 AND seq IN (SELECT seq FROM messages
           WHERE type='m2:state:found' AND from_addr=?1 AND seq<?2 AND stored_at<?3)",
        params![s(m, "from"), seq, crate::util::now() - FOUND_SECS],
    )?;
    Ok(())
}

/// ORCH-3535 (B2): a device reads only the newest quiet snapshot of a ticket (`state` `ticket` from the ticket's own
/// workspace), so a phone that missed a busy day catches up with one row per ticket. Order is the snapshot's ticket
/// revision (`state.rev`, the workspace counts it up per ticket), never the arrival: an older revision that comes late
/// is hidden itself. A full snapshot covers every older one; a light one (`ticket_view.light`, an overlay on the last
/// full page) covers only older light ones. Hidden = the row's device line is cleared (`dev = 0`): the row itself, its
/// signed bytes, the inbox and subscriber lines stay. Questions, results and failures are messages and requests, never
/// `state` `ticket`, so they are never hidden. A snapshot without a revision is left alone. Only snapshots to the same
/// address count (`person`, or one group chat): those reach the same devices, so none loses a page another did not get.
fn newest_snapshot_only(c: &Connection, seq: i64, m: &Value) -> rusqlite::Result<()> {
    if s(m, "kind") != "state" || s(m, "subtype") != "ticket" {
        return Ok(());
    }
    let (ws, ticket) = (s(m, "from"), s(&m["ticket"], "id"));
    let Some(rev) = m["state"]["rev"].as_i64() else {
        return Ok(());
    };
    if !fanout::is_ws(ws) || ticket.is_empty() || s(&m["ticket"], "owner") != ws {
        return Ok(());
    }
    let light = (m["state"]["ticket_view"]["light"] == json!(true)) as i64;
    let to = s(m, "to");
    c.execute(
        "INSERT OR IGNORE INTO ticket_snaps(seq,ws,ticket,to_addr,rev,light) VALUES(?1,?2,?3,?4,?5,?6)",
        params![seq, ws, ticket, to, rev, light],
    )?;
    // the older ones this one covers
    c.execute(
        "UPDATE fan_rows SET dev=0 WHERE dev=1 AND seq IN (SELECT seq FROM ticket_snaps
           WHERE ws=?1 AND ticket=?2 AND to_addr=?6 AND seq<>?3 AND rev<?4 AND (?5=0 OR light=1))",
        params![ws, ticket, seq, rev, light, to],
    )?;
    // a newer one that covers this one: this one is old news
    let newer: bool = c.query_row(
        "SELECT EXISTS(SELECT 1 FROM ticket_snaps WHERE ws=?1 AND ticket=?2 AND to_addr=?6 AND seq<>?3 AND rev>?4
           AND (light=0 OR ?5=1))",
        params![ws, ticket, seq, rev, light, to],
        |r| r.get(0),
    )?;
    if newer {
        c.execute("UPDATE fan_rows SET dev=0 WHERE seq=?1", [seq])?;
    }
    Ok(())
}

fn seq_of(c: &Connection, id: &str) -> rusqlite::Result<i64> {
    c.query_row("SELECT seq FROM messages WHERE id=?1", [id], |r| r.get(0))
}

/// Store one checked v2 message once and index it. `digest` = the submitted content's, for duplicate checks.
/// A workspace's own message on the new path: with its envelope handed on and the signed bytes' digest kept
/// (signgate::V2Check), then indexed like every row.
fn store_checked(
    c: &Connection,
    key: &crate::crypto::Key,
    m: &mut Value,
    digest: &str,
    chk: &crate::signgate::V2Check,
) -> Res<()> {
    chk.attach(m);
    // ORCH-3729: row and index lines together (see store_once)
    atomic(c, || {
        chk.store(c, key, &msgv2::storage_row(m), digest)?;
        let seq = seq_of(c, s(m, "id"))?;
        index(c, key, seq, m, s(m, "to"))?;
        Ok(())
    })
}

fn store_once(
    c: &Connection,
    key: &crate::crypto::Key,
    m: &Value,
    digest: &str,
) -> rusqlite::Result<i64> {
    // ORCH-3729: the row and its index lines go in together; a stored row without fan lines would be answered as
    // a duplicate on the retry and never reach anyone
    atomic(c, || {
        store::insert_message(c, key, &msgv2::storage_row(m), digest)?;
        let seq = seq_of(c, s(m, "id"))?;
        index(c, key, seq, m, s(m, "to"))?;
        Ok(seq)
    })
}

/// ORCH-3729: run `f` as one unit on the shared connection: when it fails, everything it wrote is rolled back. A
/// savepoint, so it nests inside a caller's transaction too.
fn atomic<T, E: From<rusqlite::Error>>(
    c: &Connection,
    f: impl FnOnce() -> Result<T, E>,
) -> Result<T, E> {
    let outer = c.is_autocommit();
    c.execute_batch("SAVEPOINT feed_unit")?;
    match f() {
        Ok(v) => {
            if let Err(e) = c.execute_batch("RELEASE feed_unit") {
                if outer && !c.is_autocommit() {
                    let _ = c.execute_batch("ROLLBACK");
                }
                return Err(e.into());
            }
            Ok(v)
        }
        Err(e) => {
            let undone = c.execute_batch("ROLLBACK TO feed_unit").is_ok()
                && c.execute_batch("RELEASE feed_unit").is_ok();
            if !undone && outer && !c.is_autocommit() {
                let _ = c.execute_batch("ROLLBACK");
            }
            Err(e)
        }
    }
}

/// After the old path stored a v2 message (api.rs, msgv2_api.rs): index it so devices see command cards, device
/// writes and items to `phones`, and note an owner's item state (never refused here: the old path keeps its rules).
pub fn after_old_store(
    c: &Connection,
    key: &crate::crypto::Key,
    m: &Value,
) -> rusqlite::Result<()> {
    let to = s(m, "to");
    if to.starts_with("ph_") {
        return Ok(()); // one phone: no longer a target in §12 (cut-over)
    }
    let seq = seq_of(c, s(m, "id"))?;
    index(c, key, seq, m, to)?;
    if s(m, "kind") == "state" && s(m, "subtype") == "item" {
        let _ = owner_state(c, key, s(m, "from"), &m["state"]);
    }
    Ok(())
}

// ---------- item state (§12.3, §12.4) ----------

/// The relay's state of one item: `{value, rev, where, by, at}` plus whether the relay wrote it.
fn item_state(c: &Connection, item: &str) -> rusqlite::Result<(Value, bool)> {
    Ok(c.query_row(
        "SELECT value, rev, place, by, at, by_relay FROM item_state WHERE item=?1",
        [item],
        |r| {
            Ok((
                json!({"value": r.get::<_, String>(0)?, "rev": r.get::<_, i64>(1)?,
                    "where": r.get::<_, Option<String>>(2)?, "by": r.get::<_, Option<String>>(3)?,
                    "at": r.get::<_, Option<String>>(4)?}),
                r.get::<_, i64>(5)? != 0,
            ))
        },
    )
    .optional()?
    .unwrap_or((json!({"value": "open", "rev": 0}), false)))
}

/// An owner's `state` `item` (§12.4): it must name a `rev` above the relay's and move the item forward, confirm or
/// override the relay's value. `Err` with the words for a `409`.
fn owner_state(c: &Connection, key: &crate::crypto::Key, sender: &str, st: &Value) -> Res<()> {
    let of = s(st, "of");
    let Some(item) = msgv2::stored(c, key, of)? else {
        return Ok(()); // a v1 question: no relay state for it
    };
    if fanout::owner_of(&item) != sender {
        if !msgv2::knows_item(c, of, &item, sender)? {
            return Err(not_found("No such message to update."));
        }
        return Err(not_allowed(
            "You may not send this state: only the item's owner settles it.",
        ));
    }
    let (cur, by_relay) = item_state(c, of)?;
    let rev = st["rev"].as_i64().unwrap_or(0);
    let value = s(st, "value");
    let fold = Fold {
        value: s(&cur, "value").to_string(),
        where_: cur["where"].as_str().map(str::to_string),
        from_relay: by_relay,
    };
    let cur_rev = cur["rev"].as_i64().unwrap_or(0);
    if rev <= cur_rev {
        return Err(conflict(format!(
            "The relay has a newer state of this item (rev {cur_rev}). Send yours with a higher rev."
        )));
    }
    if value != fold.value && !fanout::fold_moves(&fold, value, false) {
        return Err(conflict(format!(
            "This item is {} already; a state never moves back.",
            fold.value
        )));
    }
    c.execute(
        "INSERT INTO item_state(item,owner,value,rev,place,by,at,by_relay) VALUES(?1,?2,?3,?4,?5,?6,?7,0)
         ON CONFLICT(item) DO UPDATE SET value=?3, rev=?4, place=?5, by=?6, at=?7, by_relay=0",
        params![of, sender, value, rev, st["where"].as_str(), st["by"].as_str(), st["at"].as_str()],
    )?;
    Ok(())
}

// ---------- workspace sends to person or a chat ----------

/// `POST /v1/messages` with `to` = `person` or a chat id (§12.1). Called by api.rs after auth, `from`, the
/// envelope rule and the duplicate check. Returns the stored message.
pub(crate) fn accept_ws(
    c: &Connection,
    key: &crate::crypto::Key,
    me: &str,
    mut m: Value,
    digest: &str,
    chk: &crate::signgate::V2Check,
    taken: &crate::api::IdUse,
) -> Res<Value> {
    if fanout::ms_ingress(&m) == "refused_relay_field" {
        return Err(invalid(
            "`via` and `relay` are set only by the relay. Send the message without them.",
        ));
    }
    msgv2::check_shape(&m)?;
    if fanout::ms_cutover(&m) != "ok" {
        return Err(invalid(
            "A chat message goes to its own chat: `to` must equal `chat`.",
        ));
    }
    let (kind, sub) = (s(&m, "kind").to_string(), s(&m, "subtype").to_string());
    if kind == "command" {
        return Err(invalid("A command goes to one workspace (its target)."));
    }
    if kind == "message" && (sub == "answer" || sub == "decision") {
        return Err(invalid(
            "An answer or decision goes to the workspace that asked.",
        ));
    }
    let to = s(&m, "to").to_string();
    if fanout::is_chat(&to) {
        match chat(c, &to)? {
            None => {
                return Err(not_found(
                    "No such chat. Its host registers it first (PUT /v1/chats/<chat>).",
                ))
            }
            // ORCH-2798: a member's line goes to the host's inbox; nothing is stored for an unlinked host
            Some(ch) if s(&ch, "host") != me && crate::idle::unlinked(c, s(&ch, "host")) => {
                return Err(not_allowed(crate::idle::unlinked_refusal(
                    c,
                    s(&ch, "host"),
                )))
            }
            Some(ch) if !member(&ch, me) => {
                return Err(not_allowed("You are not a member of this chat."))
            }
            Some(_) => {}
        }
    }
    let world = world_for(c, key, &m)?;
    if kind == "state" && sub == "read" {
        return ws_read(c, key, me, m, digest, chk, taken);
    }
    match fanout::reach(&world, &m) {
        Err("unknown_chat") => {
            return Err(not_found(
                "No such chat. Its host registers it first (PUT /v1/chats/<chat>).",
            ))
        }
        Err("refused_not_member") => return Err(not_allowed("You are not a member of this chat.")),
        Err(e) => return Err(invalid(format!("This message cannot be sent ({e})."))),
        Ok(_) => {}
    }
    // The state/grant and the message become visible together, or neither does.
    let tx = c.unchecked_transaction()?;
    let c = &tx;
    if kind == "state" {
        let st = &m["state"];
        match sub.as_str() {
            "item" => {
                if msgv2::stored(c, key, s(st, "of"))?.is_none() {
                    return Err(not_found("No such message to update."));
                }
                owner_state(c, key, me, st)?;
            }
            "grant" if s(&st["grant"], "receiver") != me => {
                return Err(not_allowed(
                    "You may not send this state: only the receiving workspace keeps its grants.",
                ))
            }
            // a grant the person's devices were told about: one a device may ask to take back (ORCH-2622)
            "grant" => msgv2::note_grant(c, &m)?,
            "ticket" if s(&m["ticket"], "owner") != me => {
                return Err(not_allowed(
                    "You may not send this state: only the ticket's workspace sends its status.",
                ))
            }
            _ => {}
        }
    }
    msgv2::check_attachments(c, me, &m)?;
    taken.refuse_other()?;
    m["via"] = json!({"by": "workspace"});
    store_checked(c, key, &mut m, digest, chk)?;
    tx.commit()?;
    Ok(m)
}

/// The chat a read mark names, as the relay knows it: a registered group chat's members, or `own` alone when the
/// chat is that workspace's own conversation (it stored rows in it). `None` = unknown; empty = someone else's.
/// A chat nobody registered has no shared member list: a workspace that writes rows under another's chat id
/// joins nothing, pushes nobody out, and its `seq` never counts for the other's marks (ORCH-3140).
fn chat_members(c: &Connection, chat_id: &str, own: &str) -> rusqlite::Result<Option<Vec<String>>> {
    if let Some(ch) = chat(c, chat_id)? {
        return Ok(Some(
            ch["members"]
                .as_array()
                .unwrap()
                .iter()
                .filter_map(|x| x.as_str().map(str::to_string))
                .collect(),
        ));
    }
    let has = |sql: &str, p: &[&str]| -> rusqlite::Result<bool> {
        c.query_row(sql, rusqlite::params_from_iter(p), |r| r.get(0))
    };
    if own.starts_with("ws_")
        && has(
            "SELECT EXISTS(SELECT 1 FROM messages WHERE chat=?1 AND from_addr=?2)",
            &[chat_id, own],
        )?
    {
        return Ok(Some(vec![own.to_string()]));
    }
    let known = has(
        "SELECT EXISTS(SELECT 1 FROM messages WHERE chat=?1 AND from_addr LIKE 'ws\\_%' ESCAPE '\\')",
        &[chat_id],
    )?;
    Ok(known.then(Vec::new))
}

/// The chat's last line: the highest `seq` its own workspaces stored (the host of a group chat gives them).
fn last_seq(c: &Connection, chat_id: &str, inside: &[String]) -> rusqlite::Result<i64> {
    c.query_row(
        "SELECT COALESCE(MAX(m.chat_seq),0) FROM messages m JOIN json_each(?2) j ON m.from_addr=j.value
         WHERE m.chat=?1",
        params![chat_id, serde_json::to_string(inside).unwrap()],
        |r| r.get(0),
    )
}

enum Mark {
    Moved(i64),
    Kept(i64),
}

/// §12.6: move `reader`'s mark on `chat` (checked to be one the writer may read). Beyond the last seq → `422`.
fn move_mark(
    c: &Connection,
    reader: &str,
    chat_id: &str,
    inside: &[String],
    upto: i64,
) -> Res<Mark> {
    let cur: i64 = c
        .query_row(
            "SELECT read_up_to FROM read_marks WHERE reader=?1 AND chat=?2",
            params![reader, chat_id],
            |r| r.get(0),
        )
        .optional()?
        .unwrap_or(0);
    match fanout::mark_step(cur, upto, last_seq(c, chat_id, inside)?) {
        "refused_beyond_last" => Err(invalid("This chat has no line that far yet.")),
        "kept" => Ok(Mark::Kept(cur)),
        _ => {
            c.execute(
                "INSERT INTO read_marks(reader,chat,read_up_to,at) VALUES(?1,?2,?3,?4)
                 ON CONFLICT(reader,chat) DO UPDATE SET read_up_to=?3, at=?4",
                params![reader, chat_id, upto, now()],
            )?;
            Ok(Mark::Moved(upto))
        }
    }
}

/// A workspace's own dashboard read mark (`reader: human:workspace`), sent once to `person` or its chat.
fn ws_read(
    c: &Connection,
    key: &crate::crypto::Key,
    me: &str,
    mut m: Value,
    digest: &str,
    chk: &crate::signgate::V2Check,
    taken: &crate::api::IdUse,
) -> Res<Value> {
    let Some(reader) = fanout::ms_reader(&m) else {
        return Err(not_allowed(
            "A workspace marks only its own dashboard as read (`reader: human:workspace`).",
        ));
    };
    let chat_id = s(&m, "chat").to_string();
    let Some(inside) = chat_members(c, &chat_id, me)? else {
        return Err(not_found("No such chat."));
    };
    if !inside.iter().any(|w| w == me) {
        return Err(not_allowed("You are not in this chat."));
    }
    let upto = m["state"]["read_up_to"].as_i64().unwrap_or(0);
    // ORCH-3729: the mark moves only together with its stored message
    atomic(c, || {
        match move_mark(c, &reader, &chat_id, &inside, upto)? {
            Mark::Kept(n) => Ok(json!({"id": m["id"], "kept": true, "read_up_to": n})),
            Mark::Moved(_) => {
                taken.refuse_other()?;
                m["via"] = json!({"by": "workspace"});
                store_checked(c, key, &mut m, digest, chk)?;
                crate::news::kept(crate::news::dashboard_read(c, me, &chat_id));
                Ok(m)
            }
        }
    })
}

// ---------- device writes ----------

/// The device's signature over the exact message it sends (§12.5): the msgsig.md envelope, purpose `msg`, made
/// with the key it registered at pairing. The signed bytes are the `orch.msg/2` message itself (without the
/// envelope), read strictly, and must say exactly what the request says.
/// Returns the SHA-256 of the signed bytes (kept with the stored write: the replay check of msgsig.md).
fn check_device_sig(c: &Connection, pid: &str, m: &Value, env: Option<&Value>) -> Res<String> {
    let Some(raw) = crate::phonekeys::raw_key(c, pid) else {
        return Err(err(
            StatusCode::FORBIDDEN,
            "no_key",
            "This device has no signing key. Sign in on it again to answer, decide or mark as read.",
        ));
    };
    let bad = || {
        err(
            StatusCode::UNPROCESSABLE_ENTITY,
            "bad_signature",
            "The signature does not check with this device's key.",
        )
    };
    let env = env.ok_or_else(bad)?;
    // the same check as a workspace's signed orch.msg/2 (msgsig.md, ORCH-2743), with the key from the pairing
    let read_err = std::cell::RefCell::new(None);
    let lookup = |id: &str| -> Option<String> { msgsig::stored_digest(c, id, &read_err) };
    let (_, v) = msgsig::relay_check_v2(env, pid, &[raw], lookup).map_err(|e| match e {
        msgsig::SigError::Replayed => {
            conflict("This message id was already used for another message.")
        }
        _ => bad(),
    })?;
    if let Some(e) = read_err.into_inner() {
        return Err(e.into());
    }
    if Value::Object(v.msg) != *m {
        return Err(err(
            StatusCode::UNPROCESSABLE_ENTITY,
            "signed_mismatch",
            "The request does not say what the signed message says.",
        ));
    }
    Ok(sha256_hex(&v.signed))
}

/// The device's kind as workspaces see it (a web app browser is a "browser" to them, ORCH-4140).
fn device_kind(c: &Connection, pid: &str) -> rusqlite::Result<String> {
    c.query_row("SELECT kind FROM phones WHERE id=?1", [pid], |r| {
        r.get::<_, String>(0)
    })
    .map(|k| crate::webapp::outward_kind(&k).to_string())
}

fn conflict_with(code: &'static str, msg: &str, settled: Value) -> Response {
    (
        StatusCode::CONFLICT,
        Json(json!({"error": code, "message": msg, "settled": settled})),
    )
        .into_response()
}

/// `POST /v1/feed/messages`: one signed `orch.msg/2` from a device to one workspace on its list (§12.3, §12.5).
async fn device_send(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Response> {
    let mut msg = parse_body(&body)?;
    let env = msg.as_object_mut().and_then(|o| o.remove("envelope"));
    let out = {
        let c = app.db.lock().unwrap();
        let (pid, _, list) = auth::phone(&c, &h)?;
        if fanout::ms_ingress(&msg) == "refused_relay_field" {
            return Err(invalid(
                "`via` and `relay` are set only by the relay. Send the message without them.",
            ));
        }
        if msg["schema"] != SCHEMA_V2 {
            return Err(invalid("Send an orch.msg/2 message here."));
        }
        if msg["from"].as_str() != Some(&pid) {
            return Err(forbidden("`from` must be this device."));
        }
        let to = s(&msg, "to").to_string();
        if !fanout::is_ws(&to) {
            return Err(invalid("A device sends to one workspace on its list."));
        }
        if !list.contains(&to) {
            return Err(not_allowed("That workspace is not on this device's list."));
        }
        // ORCH-2798: nothing is stored (or settled) for an unlinked workspace
        if crate::idle::unlinked(&c, &to) {
            return Err(not_allowed(crate::idle::unlinked_refusal(&c, &to)));
        }
        let signed_digest = check_device_sig(&c, &pid, &msg, env.as_ref())?;
        let mid = s(&msg, "id").to_string();
        msgv2::check_shape(&msg)?;
        // files a write names are ones this device uploaded, with the same size and hash (§4.5)
        msgv2::check_attachments(&c, &pid, &msg)?;
        let kind = device_kind(&c, &pid)?;
        let digest = sha256_hex(&serde_json::to_vec(&msg).unwrap());
        let (k, sub) = (s(&msg, "kind").to_string(), s(&msg, "subtype").to_string());
        let env = env.unwrap_or(Value::Null);
        let resp = if k == "message" && (sub == "answer" || sub == "decision") {
            settle(&c, &app.key, &pid, &kind, &list, msg, env, &digest)?
        } else {
            // the same id again: identical = duplicate, else conflict
            if let Some((d, f)) = c
                .query_row(
                    "SELECT digest,from_addr FROM messages WHERE id=?1",
                    [s(&msg, "id")],
                    |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
                )
                .optional()?
            {
                if d == digest && f == pid {
                    return Ok((
                        StatusCode::OK,
                        Json(json!({"id": msg["id"], "duplicate": true})),
                    )
                        .into_response());
                }
                return Err(conflict(
                    "This message id was already used for another message.",
                ));
            }
            if k == "state" && sub == "read" {
                device_read(&c, &app.key, &pid, &kind, &list, msg, env, &digest)?
            } else {
                let via = json!({"by": kind, "person": format!("human:{pid}"), "verified": true});
                match msgv2::accept(&c, &app.key, &pid, msg, via)? {
                    Out::V2(mut m) => {
                        m["envelope"] = env;
                        store_once(&c, &app.key, &m, &digest)?;
                        crate::news::kept(crate::news::own_line(&c, &pid, &m));
                        (StatusCode::CREATED, Json(json!({"id": m["id"]}))).into_response()
                    }
                    Out::V1(_) => {
                        return Err(needs_update("That workspace needs an update for this."))
                    }
                }
            }
        };
        // a stored write keeps the digest of its signed bytes: the same bytes again are a retry, other bytes
        // under its id a replay (msgsig.md)
        if resp.status() == StatusCode::CREATED {
            crate::signgate::mark(&c, &mid, &signed_digest)?;
        }
        resp
    };
    app.notify.notify_waiters();
    Ok(out)
}

/// A device read mark (§12.6): the reader is the device's person, whatever `state.reader` says.
#[allow(clippy::too_many_arguments)]
fn device_read(
    c: &Connection,
    key: &crate::crypto::Key,
    pid: &str,
    kind: &str,
    list: &[String],
    mut m: Value,
    env: Value,
    digest: &str,
) -> Res<Response> {
    let chat_id = s(&m, "chat").to_string();
    let Some(inside) = chat_members(c, &chat_id, s(&m, "to"))? else {
        return Err(not_found("No such chat."));
    };
    if !inside.iter().any(|w| list.contains(w)) || !inside.contains(&s(&m, "to").to_string()) {
        return Err(not_allowed(
            "This chat is not one of this device's workspaces.",
        ));
    }
    let reader = format!("human:{pid}");
    let upto = m["state"]["read_up_to"].as_i64().unwrap_or(0);
    // ORCH-3729: the mark moves only together with its stored message
    atomic(c, || {
        Ok(match move_mark(c, &reader, &chat_id, &inside, upto)? {
            Mark::Kept(n) => (
                StatusCode::OK,
                Json(json!({"id": m["id"], "kept": true, "read_up_to": n})),
            )
                .into_response(),
            Mark::Moved(n) => {
                m["state"]["reader"] = reader.clone().into();
                m["via"] = json!({"by": kind, "person": reader, "verified": true});
                m["envelope"] = env;
                store_once(c, key, &m, digest)?;
                crate::news::kept(crate::news::chat_read(c, pid, s(&m, "to"), &chat_id));
                (
                    StatusCode::CREATED,
                    Json(json!({"id": m["id"], "read_up_to": n})),
                )
                    .into_response()
            }
        })
    })
}

/// What an answer or decision that came by the old path settled (before the relay kept item state).
fn old_settled(
    c: &Connection,
    key: &crate::crypto::Key,
    item: &str,
    sub: &str,
) -> rusqlite::Result<Option<Value>> {
    let id: Option<String> = c
        .query_row(
            "SELECT id FROM messages WHERE reply_to=?1 AND type=?2 ORDER BY seq LIMIT 1",
            params![item, format!("m2:message:{sub}")],
            |r| r.get(0),
        )
        .optional()?;
    let Some(id) = id else { return Ok(None) };
    let m = msgv2::stored(c, key, &id)?.unwrap_or_default();
    let value = if sub == "answer" {
        "answered"
    } else if s(&m["decision"], "choice") == "no" {
        "refused"
    } else {
        "allowed"
    };
    Ok(Some(
        json!({"value": value, "where": "workspace", "at": m["created_at"]}),
    ))
}

/// §12.3: check and settle a device's answer or decision at once (compare-and-set, first wins), write the relay's
/// `state` `item`, and hand the signed write to the owner's inbox.
#[allow(clippy::too_many_arguments)]
fn settle(
    c: &Connection,
    key: &crate::crypto::Key,
    pid: &str,
    kind: &str,
    list: &[String],
    msg: Value,
    env: Value,
    digest: &str,
) -> Res<Response> {
    let sub = s(&msg, "subtype").to_string();
    let rt = s(&msg, "reply_to").to_string();
    let Some(item) = msgv2::stored(c, key, &rt)? else {
        return Err(not_found(if sub == "answer" {
            "No such request to answer."
        } else {
            "No such command to decide."
        }));
    };
    let is_cmd = s(&item, "kind") == "command";
    let owner = fanout::owner_of(&item).to_string();
    let wants = if is_cmd { "command" } else { "request" };
    if s(&item, "kind") != wants
        || (sub == "decision") != is_cmd
        || s(&msg, "to") != owner
        || !list.contains(&owner)
    {
        return Err(not_allowed(format!(
            "That is not a {wants} for this device to settle."
        )));
    }
    // only an item this device sees in its feed (a request between two workspaces is not the person's to answer)
    let visible: bool = c.query_row(
        "SELECT EXISTS(SELECT 1 FROM fan_rows f JOIN messages m ON m.seq=f.seq JOIN json_each(?2) j ON f.ws=j.value
         WHERE m.id=?1 AND f.dev=1)",
        params![rt, serde_json::to_string(list).unwrap()],
        |r| r.get(0),
    )?;
    if !visible {
        return Err(not_allowed(format!(
            "That is not a {wants} for this device to settle."
        )));
    }
    let Some(cid) = msg[&sub]["client_id"].as_str().map(str::to_string) else {
        return Err(invalid(
            "An answer or decision from a device needs its client_id.",
        ));
    };
    // ORCH-4140: Always, a command approval and Merge from a web browser need a fresh authenticator code
    if crate::webapp::is_web(c, pid)
        && !crate::webapp::stepped_up(c, pid)
        && crate::webapp::answer_needs_step_up(&item, &msg)
    {
        return Err(crate::webapp::step_up_needed());
    }
    let (cur, _) = item_state(c, &rt)?;
    let settled_now = |cur: &Value| json!({"value": cur["value"], "rev": cur["rev"], "where": cur["where"], "at": cur["at"]});
    // the same client_id again: identical = the first result again, anything else = conflict (§3.1)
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
                Json(json!({"id": old_id, "client_id": cid, "settled": settled_now(&cur), "duplicate": true})),
            )
                .into_response());
        }
        return Err(conflict(
            "This client_id was already used for another answer.",
        ));
    }
    if c.query_row(
        "SELECT 1 FROM messages WHERE id=?1",
        [s(&msg, "id")],
        |_| Ok(()),
    )
    .optional()?
    .is_some()
    {
        return Err(conflict(
            "This message id was already used for another message.",
        ));
    }
    let already = |v: Value| {
        let (code, words) = if is_cmd {
            ("already_decided", "This command was already decided.")
        } else {
            ("already_answered", "This request was already answered.")
        };
        conflict_with(code, words, v)
    };
    if cur["rev"] == 0 {
        if let Some(v) = old_settled(c, key, &rt, &sub)? {
            return Ok(already(v));
        }
    }
    let person = format!("human:{pid}");
    let mut signed = msg.clone();
    signed[&sub]["by"] = person.clone().into();
    let at = fmt_time(now());
    let st = match fanout::settle_step(&item, &cur, &signed, kind, &at) {
        Settle::Already(v) => return Ok(already(v)),
        Settle::Refused(r) => {
            return Err(match r {
                "refused_not_person" | "refused_not_respondent" => {
                    not_allowed("This device's person may not settle this item.")
                }
                "refused_expired" => invalid("This item has expired."),
                "refused_params" => invalid("The decision is for another version of this command."),
                "refused_option" => invalid("That is not an option of this request."),
                "refused_grant_scope" => invalid("The Always does not fit this command."),
                other => invalid(format!("This answer is refused ({other}).")),
            })
        }
        Settle::Settled(st) => st,
    };
    let tx = c.unchecked_transaction()?;
    // compare-and-set: only from the state read above (the database lock makes this the only writer; the rev
    // condition keeps it right even without it)
    let n = tx.execute(
        "INSERT INTO item_state(item,owner,value,rev,place,by,at,by_relay) VALUES(?1,?2,?3,?4,?5,?6,?7,1)
         ON CONFLICT(item) DO UPDATE SET value=?3, rev=?4, place=?5, by=?6, at=?7, by_relay=1
         WHERE item_state.rev=?8",
        params![rt, owner, s(&st, "value"), st["rev"].as_i64(), kind, person, at, cur["rev"].as_i64().unwrap_or(0)],
    )?;
    if n != 1 {
        drop(tx);
        let (now_st, _) = item_state(c, &rt)?;
        return Ok(already(settled_now(&now_st)));
    }
    // the signed write itself, to the owner's inbox (its re-check) and the owner's devices
    let mut w = signed;
    w["via"] = json!({"by": kind, "person": person, "verified": true});
    w["envelope"] = env;
    store_once(&tx, key, &w, digest)?;
    tx.execute(
        "INSERT INTO phone_client_ids(phone,client_id,msg_id) VALUES(?1,?2,?3)",
        params![pid, cid, w["id"].as_str()],
    )?;
    if !is_cmd {
        let accepts = s(&item, "subtype") == "review" && s(&w["answer"], "option") == "accept";
        crate::news::kept(crate::news::own_answer(
            &tx,
            pid,
            &owner,
            item["ticket"]["id"].as_str(),
            accepts,
        ));
    }
    // the relay's own state of the item, from its owner, labelled by the `relay` envelope field (§12.3)
    let mut state = json!({"of": rt});
    for (k, v) in st.as_object().unwrap() {
        state[k] = v.clone();
    }
    let mut ev = json!({"schema": SCHEMA_V2, "id": rand_id("m_", 16), "from": owner,
        "to": if is_cmd { s(&item, "from") } else { s(&item, "to") }, "created_at": at, "kind": "state",
        "subtype": "item", "reply_to": rt, "state": state,
        "via": {"by": "relay"}, "relay": {"settled": true, "at": at}});
    for k in ["chat", "ticket"] {
        if let Some(v) = item.get(k) {
            ev[k] = v.clone();
        }
    }
    let ev_digest = sha256_hex(&serde_json::to_vec(&ev).unwrap());
    store_once(&tx, key, &ev, &ev_digest)?;
    tx.commit()?;
    Ok((
        StatusCode::CREATED,
        Json(json!({"id": w["id"], "settled": {"value": st["value"], "rev": st["rev"], "where": st["where"], "at": at}})),
    )
        .into_response())
}

// ---------- the device feed ----------

/// Shared by the feed and read-aloud: current workspaces, pairing time, and the feed cursor.
pub(crate) const DEVICE_VISIBLE: &str = "stored_at>=:since AND seq IN (
    SELECT f.seq FROM fan_rows f JOIN json_each(:workspaces) j ON f.ws=j.value
    WHERE f.dev=1 AND f.seq>:after)";

/// ORCH-6634: a question (any request) that was still open when the device paired: no settled state and no answer
/// from before (`old_settled`: one that came by the old path has no state). `m` = the messages row, `since` the
/// pairing time, `since_at` the same as the item states write it. One settled later stays, so its state never
/// stands alone.
pub(crate) fn open_ask(m: &str, since: &str, since_at: &str) -> String {
    format!(
        "({m}.type LIKE 'm2:request:%' AND NOT EXISTS (SELECT 1 FROM item_state i
            WHERE i.item={m}.id AND i.value NOT IN ('open','read') AND COALESCE(i.at,'')<{since_at})
          AND NOT EXISTS (SELECT 1 FROM messages a WHERE a.reply_to={m}.id AND a.stored_at<{since}
            AND a.type IN ('m2:message:answer','m2:message:decision')))"
    )
}

/// One page of a device's feed (§12.2): rows it is a target of through a workspace on its list (read now), stored
/// since it paired (a web app browser: since the person's first device, `webapp::reads`), after `after`, oldest first.
/// Questions that were open when it paired come too, else a new person reads "Nothing waits for you" (ORCH-6634).
fn page(
    c: &Connection,
    key: &crate::crypto::Key,
    pid: &str,
    after: i64,
    limit: usize,
) -> Res<(Vec<Value>, Option<i64>, bool)> {
    let list: String = c.query_row("SELECT workspaces FROM phones WHERE id=?1", [pid], |r| {
        r.get(0)
    })?;
    let since = crate::webapp::reads(c, pid)?.since;
    let list = serde_json::to_string(&store::parse_ws_list(&list)).unwrap_or("[]".into());
    let mut st = c.prepare(&format!(
        "SELECT {MSG_COLS} FROM messages WHERE (stored_at>=:since OR {}) AND seq IN (
            SELECT f.seq FROM fan_rows f JOIN json_each(:workspaces) j ON f.ws=j.value
            WHERE f.dev=1 AND f.seq>:after) ORDER BY seq LIMIT :limit",
        open_ask("messages", ":since", ":since_at")
    ))?;
    let mut out: Vec<store::Msg> = st
        .query_map(
            rusqlite::named_params! {":after": after, ":workspaces": list, ":since": since,
            ":since_at": fmt_time(since), ":limit": limit as i64 + 1},
            msg_from_row,
        )?
        .collect::<Result<_, _>>()?;
    let more = out.len() > limit;
    out.truncate(limit);
    let next = out.last().map(|m| m.seq);
    let items = out
        .iter()
        .filter_map(|m| {
            let msg = store::deliverable_json(key, m)?; // ORCH-3731: held back when it cannot be opened
            // the workspace the item belongs to: the other side of a device write, a command card's target
            let peer = if fanout::is_device(&m.from) || m.typ.starts_with("m2:command:") {
                &m.to
            } else {
                &m.from
            };
            let mut it = json!({"cursor": encode_cursor(m.seq), "workspace_name": store::ws_name(c, peer),
                "message": msg});
            // who sent it, so a card says who asks even when that workspace is not on the device's list (ORCH-2854)
            if !fanout::is_device(&m.from) {
                if let Some(n) = store::ws_name(c, &m.from) {
                    it["from_name"] = n.into();
                }
            }
            Some(it)
        })
        .collect();
    Ok((items, next, more))
}

fn cursor_arg(a: Option<&String>) -> Res<i64> {
    match a.filter(|a| !a.is_empty()) {
        None => Ok(0),
        Some(c) => decode_cursor(c).ok_or_else(|| invalid("`after` is not a place in this feed.")),
    }
}

/// `GET /v1/feed?after=&limit=` (device auth).
async fn feed(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<crate::packed::Packed> {
    let limit = q
        .get("limit")
        .and_then(|l| l.parse::<usize>().ok())
        .unwrap_or(100)
        .clamp(1, 200);
    let after = cursor_arg(q.get("after"))?;
    let c = app.db.lock().unwrap();
    let (pid, _, _) = auth::phone(&c, &h)?;
    let (items, next, more) = page(&c, &app.key, &pid, after, limit)?;
    Ok(crate::packed::packed(
        &h,
        json!({"items": items, "next": next.map(encode_cursor), "more": more}),
    ))
}

struct Slot {
    app: AppState,
    id: String,
}

impl Drop for Slot {
    fn drop(&mut self) {
        let mut m = self.app.feed_streams.lock().unwrap();
        if let Some(n) = m.get_mut(&self.id) {
            *n = n.saturating_sub(1);
            if *n == 0 {
                m.remove(&self.id);
            }
        }
    }
}

/// The workspaces on the device's list as it is now, as a JSON array.
fn device_list(c: &Connection, pid: &str) -> rusqlite::Result<String> {
    let list: String = c.query_row("SELECT workspaces FROM phones WHERE id=?1", [pid], |r| {
        r.get(0)
    })?;
    Ok(serde_json::to_string(&store::parse_ws_list(&list)).unwrap_or("[]".into()))
}

/// ORCH-4939: did a workspace on the device's list send it something in the old format after `seen`? Those rows are
/// not feed items (the device reads them over `/v1/phone/*`), so the live stream only says that there is something
/// new. `seen` moves to the newest row stored, so each look reads only the rows that came since the last one.
fn old_format_news(c: &Connection, pid: &str, seen: &mut i64) -> rusqlite::Result<bool> {
    let (newest, news): (Option<i64>, bool) = c.query_row(
        "SELECT MAX(m.seq), COALESCE(MAX(m.type NOT LIKE 'm2:%' AND m.to_addr IN ('phones', ?1)
                AND m.from_addr IN (SELECT value FROM json_each(?2))), 0)
         FROM messages m WHERE m.seq>?3",
        rusqlite::params![pid, device_list(c, pid)?, *seen],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    *seen = newest.unwrap_or(*seen);
    Ok(news)
}

/// `GET /v1/feed/live` (device auth): SSE, `id:` = the cursor, first everything after `Last-Event-ID` (or
/// `?after=`), then live. `event: changed` (no id, empty data) = something came in the old format.
/// `event: words` (no id) = what a helper writes right now as the answer to this device's text (livewords.rs). Ends when the device is cut (signed out, removed, paired again).
async fn live(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Response> {
    let resume = h
        .get("last-event-id")
        .and_then(|v| v.to_str().ok())
        .map(String::from)
        .or_else(|| q.get("after").cloned());
    let start = cursor_arg(resume.as_ref())?;
    let (pid, tok, seen) = {
        let c = app.db.lock().unwrap();
        let (pid, _, _) = auth::phone(&c, &h)?;
        let tok: String =
            c.query_row("SELECT token_hash FROM phones WHERE id=?1", [&pid], |r| {
                r.get(0)
            })?;
        let seen: i64 = c.query_row("SELECT COALESCE(MAX(seq), 0) FROM messages", [], |r| {
            r.get(0)
        })?;
        (pid, tok, seen)
    };
    {
        let mut m = app.feed_streams.lock().unwrap();
        let n = m.entry(pid.clone()).or_insert(0);
        if *n >= MAX_STREAMS {
            return Err(err(
                StatusCode::TOO_MANY_REQUESTS,
                "too_many_streams",
                format!(
                    "This device already has {MAX_STREAMS} open live streams. Close one first."
                ),
            ));
        }
        *n += 1;
    }
    let slot = Slot {
        app: app.clone(),
        id: pid.clone(),
    };
    let stopping = app.stopping();
    let body = futures_util::stream::unfold(
        (
            start,
            seen,
            std::collections::VecDeque::<Value>::new(),
            0u64,
            app.live_words.tick.subscribe(),
        ),
        move |(mut cursor, mut seen, mut queue, mut heard, mut tick)| {
            let (app, pid, tok) = (app.clone(), pid.clone(), tok.clone());
            async move {
                loop {
                    if let Some(e) = queue.pop_front() {
                        return Some((e, (cursor, seen, queue, heard, tick)));
                    }
                    let notified = app.notify.notified();
                    tokio::pin!(notified);
                    notified.as_mut().enable();
                    let more = {
                        let c = app.db.lock().unwrap();
                        let cur: Option<String> = c
                            .query_row("SELECT token_hash FROM phones WHERE id=?1", [&pid], |r| {
                                r.get(0)
                            })
                            .optional()
                            .ok()
                            .flatten();
                        if cur.as_deref() != Some(tok.as_str()) {
                            return None; // cut: signed out, removed or paired again
                        }
                        let news = old_format_news(&c, &pid, &mut seen).unwrap_or_else(|e| {
                            tracing::warn!("feed stream: {e}");
                            false
                        });
                        if news {
                            queue.push_back(Value::Null); // no feed item: the `changed` event
                        }
                        match page(&c, &app.key, &pid, cursor, 50) {
                            Ok((items, next, more)) => {
                                if let Some(n) = next {
                                    cursor = n;
                                }
                                queue.extend(items);
                                // after the items: the answer itself comes before "nothing more to show"
                                for (n, ws, data) in app.live_words.after(&pid, heard) {
                                    heard = n;
                                    if store::phone_reaches(&c, &pid, &ws) {
                                        queue.push_back(json!({ "words": data }));
                                    }
                                }
                                more
                            }
                            Err(e) => {
                                tracing::warn!("feed stream: {}", e.message);
                                return None;
                            }
                        }
                    };
                    if queue.is_empty() && !more {
                        let pause = tokio::time::sleep(Duration::from_secs(30));
                        tokio::pin!(pause);
                        loop {
                            tokio::select! {
                                _ = &mut notified => break,
                                _ = &mut pause => break,
                                // somebody's live words: only this device's own are worth a look
                                _ = tick.changed() => {
                                    if !app.live_words.after(&pid, heard).is_empty() {
                                        break;
                                    }
                                }
                            }
                        }
                    }
                }
            }
        },
    )
    .take_until(stopping)
    .map(move |item| {
        let _open = &slot;
        if item.is_null() {
            return Ok(Event::default().event("changed").data("{}"));
        }
        if let Some(w) = item.get("words") {
            return Ok(Event::default().event("words").data(w.to_string()));
        }
        Ok::<_, Infallible>(
            Event::default()
                .id(item["cursor"].as_str().unwrap_or(""))
                .event("msg")
                .data(item.to_string()),
        )
    });
    Ok(Sse::new(body)
        .keep_alive(
            KeepAlive::new()
                .interval(Duration::from_secs(25))
                .text(" ping"),
        )
        .into_response())
}
