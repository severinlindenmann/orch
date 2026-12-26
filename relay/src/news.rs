//! News of a ticket (ORCH-5921, relay-api.md "What rings"): a phone rings for what needs its person, and for the
//! tickets that person wrote in or started on a phone. Those tickets are the rows of `ticket_news`, kept per person
//! (every device of theirs), or per device when it belongs to nobody.
//!
//! On: the person's own line, answer or start from a device. Opening a ticket, a read mark or a press on a dashboard
//! never turns it on. Off: seven days after the last own line, once the ticket is done and seen, or by the person's
//! tap. A row that is off stays (`until` = 0) until those seven days are over, so a late reply to the text that
//! started the ticket does not turn it on again.
use crate::auth;
use crate::error::*;
use crate::fanout;
use crate::state::AppState;
use crate::store;
use crate::util::*;
use axum::body::Bytes;
use axum::extract::{Path, State};
use axum::http::HeaderMap;
use axum::Json;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};

/// How long the news stay on after the person's last own line.
pub const NEWS_FOR: i64 = 7 * 86400;
/// A computer's clock may be this far behind when a line is compared with the time news were turned on.
const CLOCK_SLACK: i64 = 120;

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS ticket_news(owner TEXT NOT NULL, ws TEXT NOT NULL, ticket TEXT NOT NULL,
            at INTEGER NOT NULL, until INTEGER NOT NULL, unseen INTEGER NOT NULL DEFAULT 0,
            done INTEGER NOT NULL DEFAULT 0, line TEXT NOT NULL DEFAULT '', line_at TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(owner, ws, ticket));
         CREATE INDEX IF NOT EXISTS ticket_news_ticket ON ticket_news(ws, ticket);",
    )
}

/// Rows whose seven days are over (also the ones turned off before).
pub fn purge(c: &Connection) -> rusqlite::Result<usize> {
    c.execute(
        "DELETE FROM ticket_news WHERE at<=?1 AND until<=?2",
        [now() - NEWS_FOR, now()],
    )
}

/// A removed or signed-out device that belongs to nobody takes its news with it.
pub fn forget(c: &Connection, pid: &str) -> rusqlite::Result<usize> {
    c.execute("DELETE FROM ticket_news WHERE owner=?1", [pid])
}

/// The message these rows are about is stored already: a row that could not be written never refuses it.
pub fn kept<T: Default>(r: rusqlite::Result<T>) -> T {
    r.unwrap_or_else(|e| {
        tracing::warn!("ticket news not kept: {e}");
        T::default()
    })
}

fn s<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(Value::as_str).unwrap_or("")
}

/// The person of a device, or the device itself when it belongs to nobody.
fn owner_of(c: &Connection, pid: &str) -> rusqlite::Result<String> {
    Ok(
        c.query_row("SELECT person_id FROM phones WHERE id=?1", [pid], |r| {
            r.get::<_, Option<String>>(0)
        })
        .optional()?
        .flatten()
        .unwrap_or_else(|| pid.to_string()),
    )
}

/// The ticket id of a message in either format.
fn ticket_of(m: &Value) -> Option<&str> {
    m["ticket"].as_str().or_else(|| m["ticket"]["id"].as_str())
}

fn turn_on(c: &Connection, owner: &str, ws: &str, ticket: &str, at: i64) -> rusqlite::Result<()> {
    c.execute(
        "INSERT INTO ticket_news(owner,ws,ticket,at,until) VALUES(?1,?2,?3,?4,?5)
         ON CONFLICT(owner,ws,ticket) DO UPDATE SET at=?4, until=?5",
        params![owner, ws, ticket, at, at + NEWS_FOR],
    )?;
    Ok(())
}

// ---------- what the person does on a device ----------

/// A message device `pid` sent and the relay stored: words, a file, a recording or a Start in a ticket turn its news
/// on. A read mark, a Load (the phone sends one when a ticket is opened), a Move and a Stop (ORCH-5928) do not.
pub fn own_line(c: &Connection, pid: &str, m: &Value) -> rusqlite::Result<()> {
    let b = &m["body"];
    let quiet = ["load", "move"].iter().any(|k| b.get(*k).is_some());
    let line = match s(m, "kind") {
        "" => s(m, "type") == "text",
        "message" => !matches!(s(m, "subtype"), "answer" | "decision" | "receipt"),
        "command" => s(m, "subtype") != "stop_ticket",
        _ => false,
    };
    let ticket = ticket_of(m).or_else(|| m["command"]["ticket"]["id"].as_str());
    match ticket {
        Some(t) if line && !quiet => turn_on(c, &owner_of(c, pid)?, s(m, "to"), t, now()),
        _ => Ok(()),
    }
}

/// An answer from device `pid` to a question of `ws` about `ticket`. "Accept" ends a ticket, so it asks for no news.
pub fn own_answer(
    c: &Connection,
    pid: &str,
    ws: &str,
    ticket: Option<&str>,
    accepts: bool,
) -> rusqlite::Result<()> {
    match ticket {
        Some(t) if !accepts => turn_on(c, &owner_of(c, pid)?, ws, t, now()),
        _ => Ok(()),
    }
}

/// The ticket's id is not known yet: "Make ticket" on a phone is answered with the ticket's key alone.
fn by_key(key: &str) -> String {
    format!("key:{key}")
}

// ---------- what a workspace sends ----------

/// A workspace message to the person's devices was stored: keeps the rows of its ticket up to date and returns one
/// push per person whose ticket got new lines of the helper (`phone::push_message` reads them).
pub fn note(c: &Connection, m: &Value) -> rusqlite::Result<Vec<Value>> {
    let (ws, to) = (s(m, "from"), s(m, "to"));
    if !fanout::is_ws(ws) || !(to == "person" || to == "phones" || fanout::is_device(to)) {
        return Ok(vec![]);
    }
    let b = &m["body"];
    let t = now();
    let Some(ticket) = ticket_of(m) else {
        made_from_proposal(c, ws, m, t)?;
        return Ok(vec![]);
    };
    if m["ticket"]["owner"].as_str().is_some_and(|o| o != ws) {
        return Ok(vec![]);
    }
    let key = crate::rules::ticket_key(&m["key"])
        .or_else(|| crate::rules::ticket_key(&m["ticket"]["key"]));
    if let Some(k) = key {
        c.execute(
            "UPDATE OR IGNORE ticket_news SET ticket=?3 WHERE ws=?1 AND ticket=?2",
            params![ws, by_key(k), ticket],
        )?;
    }
    if let Some(r) = m["reply_to"].as_str() {
        started_by(c, ws, ticket, r)?;
    }
    let snapshot = m["kind"] == "state" && m["subtype"] == "ticket";
    let view = if snapshot {
        &m["state"]["ticket_view"]
    } else {
        &b["ticket_view"]
    };
    let kind = s(&b["update"], "kind");
    let tells = matches!(kind, "result" | "question" | "failure" | "stopped");
    let mut st = c.prepare_cached(
        "SELECT owner,at,unseen,line,line_at FROM ticket_news WHERE ws=?1 AND ticket=?2 AND until>?3",
    )?;
    let rows: Vec<(String, i64, i64, String, String)> = st
        .query_map(params![ws, ticket, t], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
        })?
        .collect::<rusqlite::Result<_>>()?;
    let mut out = vec![];
    for (owner, at, unseen, line, line_at) in rows {
        if let Some(status) = view["status"].as_str() {
            c.execute(
                "UPDATE ticket_news SET done=?4 WHERE owner=?1 AND ws=?2 AND ticket=?3",
                params![owner, ws, ticket, status == "done"],
            )?;
        }
        let (n, newest) = new_lines(view, at, &line, &line_at);
        if let Some((id, when)) = newest {
            c.execute(
                "UPDATE ticket_news SET line=?4, line_at=?5 WHERE owner=?1 AND ws=?2 AND ticket=?3",
                params![owner, ws, ticket, id, when],
            )?;
        }
        // a result that carries the page with the helper's last line is one piece of news, not two
        let more = if tells { 1 } else { n };
        if more == 0 {
            continue;
        }
        c.execute(
            "UPDATE ticket_news SET unseen=unseen+?4 WHERE owner=?1 AND ws=?2 AND ticket=?3",
            params![owner, ws, ticket, more],
        )?;
        if tells {
            continue; // pushed as the message it is
        }
        let total = unseen + more;
        let words = if total == 1 {
            "1 new line".to_string()
        } else {
            format!("{total} new lines")
        };
        let mut q = json!({"id": m["id"], "from": ws, "to": "phones", "type": "text", "ticket": ticket,
            "body": {"text": words}, "news": {"owner": owner, "new": total, "rings": unseen == 0}});
        if let Some(k) = key {
            q["key"] = k.into();
        }
        out.push(q);
    }
    Ok(out)
}

/// The helper's chat lines at the end of the page that this person's row does not know yet, and the newest of them
/// (id, time). It stops at a line of a person: what stands before it is older than what they wrote.
fn new_lines(
    view: &Value,
    on_at: i64,
    line: &str,
    line_at: &str,
) -> (i64, Option<(String, String)>) {
    let (mut n, mut newest, mut after_person) = (0, None, false);
    let mut oldest = String::new();
    for h in view["history_tail"].as_array().into_iter().flatten().rev() {
        if h["chat"] != true {
            continue;
        }
        if h["role"] == "person" {
            after_person = true;
            break;
        }
        let at = s(h, "at");
        let id = h["id"].as_str().unwrap_or(at);
        if id == line || at < line_at {
            break;
        }
        if newest.is_none() {
            newest = Some((id.to_string(), at.to_string()));
        }
        oldest = at.to_string();
        n += 1;
    }
    // the first page after the news were turned on may be older than the person's own line
    if line.is_empty() && !after_person && n > 0 {
        let when =
            time::OffsetDateTime::parse(&oldest, &time::format_description::well_known::Rfc3339)
                .map(|x| x.unix_timestamp())
                .unwrap_or(0);
        if when < on_at - CLOCK_SLACK {
            return (0, newest);
        }
    }
    (n, newest)
}

/// `reply_to` names a device's text without a ticket: this is the ticket it started. Counted from that text, and
/// only the first time, so a later reply never turns on what the person turned off.
fn started_by(c: &Connection, ws: &str, ticket: &str, reply_to: &str) -> rusqlite::Result<()> {
    let from: Option<(String, i64)> = c
        .query_row(
            "SELECT from_addr, stored_at FROM messages WHERE id=?1 AND to_addr=?2 AND ticket IS NULL
               AND from_addr LIKE 'ph\\_%' ESCAPE '\\'",
            [reply_to, ws],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    if let Some((pid, at)) = from {
        c.execute(
            "INSERT OR IGNORE INTO ticket_news(owner,ws,ticket,at,until) VALUES(?1,?2,?3,?4,?5)",
            params![owner_of(c, &pid)?, ws, ticket, at, at + NEWS_FOR],
        )?;
    }
    Ok(())
}

/// "Make ticket" pressed on a phone: the workspace says the new ticket's key, its id comes with the next message.
fn made_from_proposal(c: &Connection, ws: &str, m: &Value, t: i64) -> rusqlite::Result<()> {
    let r = &m["body"]["proposal_result"];
    let (Some(key), "made", Some(q)) = (
        crate::rules::ticket_key(&r["key"]),
        s(r, "result"),
        m["reply_to"].as_str(),
    ) else {
        return Ok(());
    };
    let pid: Option<String> = c
        .query_row(
            "SELECT from_addr FROM messages WHERE reply_to=?1 AND to_addr=?2 AND type IN ('answer','m2:message:answer')
               AND from_addr LIKE 'ph\\_%' ESCAPE '\\' ORDER BY seq LIMIT 1",
            [q, ws],
            |r| r.get(0),
        )
        .optional()?;
    match pid {
        Some(p) => turn_on(c, &owner_of(c, &p)?, ws, &by_key(key), t),
        None => Ok(()),
    }
}

// ---------- does it ring? ----------

/// Does this device ring for push `q` (after the mutes, before the text budget)? Everything does except the news of
/// a ticket: the helper's new lines and "Done", which only ring where its news are on.
pub fn rings(c: &Connection, device: &str, q: &Value) -> bool {
    let line_of = q["news"]["owner"].as_str();
    if line_of.is_none() && !is_done(q) {
        return true;
    }
    let Ok(owner) = owner_of(c, device) else {
        return true; // never lose one because of a read that failed
    };
    line_of.is_none_or(|o| o == owner) && is_on(c, &owner, s(q, "from"), s(q, "ticket"))
}

/// A result of a ticket that is done. One that waits for the person's check has the status `review` and needs them; a
/// result without the ticket's page says no status and rings, so nothing that needs them is lost.
pub fn is_done(q: &Value) -> bool {
    q["type"] == "text"
        && q["body"]["update"]["kind"] == "result"
        && (q["status"] == "done" || q["body"]["ticket_view"]["status"] == "done")
}

fn is_on(c: &Connection, owner: &str, ws: &str, ticket: &str) -> bool {
    c.query_row(
        "SELECT EXISTS(SELECT 1 FROM ticket_news WHERE owner=?1 AND ws=?2 AND ticket=?3 AND until>?4)",
        params![owner, ws, ticket, now()],
        |r| r.get(0),
    )
    .unwrap_or(false)
}

// ---------- seen, off, and what a device reads ----------

/// The person has seen the newest. A done ticket's news end here, but only when there was something new to see: a line
/// they just wrote in a done ticket still waits for its answer.
fn seen(c: &Connection, owner: &str, ws: &str, ticket: &str) -> rusqlite::Result<()> {
    c.execute(
        "UPDATE ticket_news SET until=CASE WHEN done=1 AND unseen>0 THEN 0 ELSE until END, unseen=0
         WHERE owner=?1 AND ws=?2 AND ticket=?3",
        params![owner, ws, ticket],
    )?;
    Ok(())
}

/// A ticket chat's id (message-standard.md §6.3).
fn chat_id(ws: &str, ticket: &str) -> String {
    format!(
        "c_{}",
        &sha256_hex(format!("{ws}/{ticket}").as_bytes())[..16]
    )
}

fn tickets_of_chat(
    c: &Connection,
    owner: Option<&str>,
    ws: &str,
    chat: &str,
) -> rusqlite::Result<Vec<(String, String)>> {
    let mut st = c.prepare_cached(
        "SELECT owner,ticket FROM ticket_news WHERE ws=?1 AND until>?2 AND (?3 IS NULL OR owner=?3)",
    )?;
    let rows = st
        .query_map(params![ws, now(), owner], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<rusqlite::Result<Vec<(String, String)>>>()?;
    Ok(rows
        .into_iter()
        .filter(|(_, t)| chat_id(ws, t) == chat)
        .collect())
}

/// A device of the person read this chat.
pub fn chat_read(c: &Connection, pid: &str, ws: &str, chat: &str) -> rusqlite::Result<()> {
    let owner = owner_of(c, pid)?;
    for (_, t) in tickets_of_chat(c, Some(&owner), ws, chat)? {
        seen(c, &owner, ws, &t)?;
    }
    Ok(())
}

/// The chat was read on the workspace's dashboard. The relay does not know which person that was, so nobody's news
/// end; the next line rings again.
pub fn dashboard_read(c: &Connection, ws: &str, chat: &str) -> rusqlite::Result<()> {
    for (o, t) in tickets_of_chat(c, None, ws, chat)? {
        c.execute(
            "UPDATE ticket_news SET unseen=0 WHERE owner=?1 AND ws=?2 AND ticket=?3",
            params![o, ws, t],
        )?;
    }
    Ok(())
}

/// `ticket_news` in the phone's settings: the tickets whose news are on, newest first.
pub fn list(c: &Connection, pid: &str) -> rusqlite::Result<Vec<Value>> {
    let on_list = store::phone_workspaces(c, pid);
    let mut st = c.prepare_cached(
        "SELECT ws,ticket,until,unseen FROM ticket_news
         WHERE owner=?1 AND until>?2 AND ticket NOT LIKE 'key:%' ORDER BY at DESC, ticket",
    )?;
    let rows = st
        .query_map(params![owner_of(c, pid)?, now()], |r| {
            Ok((
                r.get::<_, String>(0)?,
                json!({"workspace": r.get::<_, String>(0)?, "ticket": r.get::<_, String>(1)?,
                    "until": fmt_time(r.get(2)?), "unseen": r.get::<_, i64>(3)?}),
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok(rows
        .into_iter()
        .filter(|(w, _)| on_list.contains(w))
        .map(|(_, v)| v)
        .take(MAX_LISTED)
        .collect())
}

const MAX_LISTED: usize = 200;

fn valid_ticket(t: &str) -> bool {
    t.strip_prefix("t_").is_some_and(|r| {
        (6..=16).contains(&r.len())
            && r.bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
    })
}

/// `PATCH /v1/phone/tickets/<ws>/<ticket>`: `{news: bool}` turns the ticket's news on or off for the person,
/// `{seen: true}` says they have seen the newest.
pub async fn patch_ticket(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((ws, ticket)): Path<(String, String)>,
    body: Bytes,
) -> Res<Json<Value>> {
    let v = crate::api::parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let (pid, _, list_) = auth::phone(&c, &h)?;
    if !list_.contains(&ws) || !valid_ticket(&ticket) {
        return Err(not_found("No such ticket."));
    }
    crate::phone::check("ticket_news_request", &v)?;
    let owner = owner_of(&c, &pid)?;
    match v["news"].as_bool() {
        Some(true) => turn_on(&c, &owner, &ws, &ticket, now())?,
        Some(false) => {
            c.execute(
                "UPDATE ticket_news SET until=0, unseen=0 WHERE owner=?1 AND ws=?2 AND ticket=?3",
                params![owner, ws, ticket],
            )?;
        }
        None => {}
    }
    if v["seen"] == true {
        seen(&c, &owner, &ws, &ticket)?;
    }
    Ok(Json(json!({"ticket_news": list(&c, &pid)?})))
}
