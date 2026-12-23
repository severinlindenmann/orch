//! Relay partners, part 4: links between one workspace of ours and one of a partner's (ORCH-3386,
//! contracts/relay-partners.md section 10).
//!
//! A link passes texts in one direction only when both admins switched that direction on: each side keeps its own
//! choice and the newest choice the other relay signed (`relay-link`), and what passes is the smaller of both. Each
//! relay decides with its own row; it never trusts the other's check.
//!
//! The partner's workspace is shown to our workspace under its real id, so the bytes a workspace signs name the real
//! sender and receiver and travel unchanged. A received text is checked here (link, the key the link pins, age,
//! plain text only, limits) and then stored as an ordinary message for the one workspace of the link.
use crate::error::*;
use crate::fed;
use crate::msgsig;
use crate::partners::{self, refuse, Me, Row};
use crate::state::AppState;
use crate::util::*;
use crate::{rules, signgate, store};
use axum::body::Bytes;
use axum::extract::{Path, State};
use axum::http::{HeaderMap, StatusCode};
use axum::Json;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Map, Value};

pub const LINK_PATH: &str = "/fed/v1/link";
pub const LINK_FIELDS: [&str; 14] = [
    "v",
    "type",
    "conn_id",
    "from_relay",
    "to_relay",
    "link_id",
    "ver",
    "ws",
    "ws_name",
    "ws_key",
    "peer_ws",
    "send",
    "recv",
    "created_ms",
];
/// Links of one partner, and offers of it nobody answered yet.
pub const MAX_LINKS: i64 = 100;
pub const MAX_OFFERS: i64 = 20;
/// An offer nobody answered ends after this long.
pub const OFFER_KEEP_S: i64 = 14 * 86400;
/// Texts taken in 24 hours: per link and per partner.
pub const TEXTS_PER_LINK_DAY: i64 = 500;
pub const TEXTS_PER_PARTNER_DAY: i64 = 2000;
/// The only body fields a text may carry to a partner (everything else belongs to one relay: tickets on phones,
/// files, groups, answers). What the sender's ticket is about never goes along: no `ticket_line`, no `update.title`.
pub const BODY_FIELDS: [&str; 6] = ["text", "via", "update", "general", "day", "by"];
/// Refusals of a statement that sending it again cannot change.
const FINAL: [&str; 7] = [
    "too_many",
    "fixed",
    "pair_linked",
    "id_taken",
    "stale",
    "unknown_link",
    "bad_field",
];

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS fed_links(partner_id TEXT NOT NULL, id TEXT NOT NULL, mine INTEGER NOT NULL,
            local_ws TEXT, local_name TEXT, local_key TEXT, our_send INTEGER NOT NULL DEFAULT 0,
            our_recv INTEGER NOT NULL DEFAULT 0, our_ver INTEGER NOT NULL DEFAULT 0,
            told_ver INTEGER NOT NULL DEFAULT 0, refused TEXT,
            remote_ws TEXT, remote_name TEXT, remote_key TEXT, their_send INTEGER NOT NULL DEFAULT 0,
            their_recv INTEGER NOT NULL DEFAULT 0, their_ver INTEGER NOT NULL DEFAULT 0,
            declined INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, PRIMARY KEY(partner_id, id));
         CREATE INDEX IF NOT EXISTS fed_links_pair ON fed_links(local_ws, remote_ws);",
    )?;
    // which link and which message an outbox or inbox row belongs to
    for t in ["fed_outbox", "fed_inbox"] {
        for col in ["link", "msg_id", "digest"] {
            let _ = c.execute(&format!("ALTER TABLE {t} ADD COLUMN {col} TEXT"), []);
        }
    }
    c.execute_batch(
        "CREATE INDEX IF NOT EXISTS fed_inbox_day ON fed_inbox(partner_id, received_at);
         CREATE INDEX IF NOT EXISTS fed_inbox_msg ON fed_inbox(msg_id);
         CREATE INDEX IF NOT EXISTS msg_unread ON messages(id) WHERE acked_at IS NULL;",
    )
}

// ------------------------------------------------------------------ a link and when it is live

#[derive(Debug, Clone)]
pub struct Link {
    pub partner_id: String,
    pub id: String,
    pub mine: bool,
    pub local_ws: Option<String>,
    pub local_name: String,
    pub local_key: String,
    pub our_send: bool,
    pub our_recv: bool,
    pub our_ver: i64,
    pub told_ver: i64,
    pub refused: Option<String>,
    pub remote_ws: Option<String>,
    pub remote_name: String,
    pub remote_key: String,
    pub their_send: bool,
    pub their_recv: bool,
    pub their_ver: i64,
    pub declined: bool,
    pub created_at: i64,
}

const COLS: &str = "partner_id, id, mine, local_ws, COALESCE(local_name,''), COALESCE(local_key,''), our_send, our_recv,
    our_ver, told_ver, refused, remote_ws, COALESCE(remote_name,''), COALESCE(remote_key,''), their_send, their_recv,
    their_ver, declined, created_at";

fn from_row(r: &rusqlite::Row) -> rusqlite::Result<Link> {
    Ok(Link {
        partner_id: r.get(0)?,
        id: r.get(1)?,
        mine: r.get(2)?,
        local_ws: r.get(3)?,
        local_name: r.get(4)?,
        local_key: r.get(5)?,
        our_send: r.get(6)?,
        our_recv: r.get(7)?,
        our_ver: r.get(8)?,
        told_ver: r.get(9)?,
        refused: r.get(10)?,
        remote_ws: r.get(11)?,
        remote_name: r.get(12)?,
        remote_key: r.get(13)?,
        their_send: r.get(14)?,
        their_recv: r.get(15)?,
        their_ver: r.get(16)?,
        declined: r.get(17)?,
        created_at: r.get(18)?,
    })
}

fn query(c: &Connection, cond: &str, p: impl rusqlite::Params) -> rusqlite::Result<Vec<Link>> {
    c.prepare(&format!(
        "SELECT {COLS} FROM fed_links WHERE {cond} ORDER BY created_at, id"
    ))?
    .query_map(p, from_row)?
    .collect()
}

pub fn get(c: &Connection, partner_id: &str, id: &str) -> rusqlite::Result<Option<Link>> {
    Ok(query(c, "partner_id=?1 AND id=?2", params![partner_id, id])?.pop())
}

pub fn of_partner(c: &Connection, partner_id: &str) -> rusqlite::Result<Vec<Link>> {
    query(c, "partner_id=?1", [partner_id])
}

/// May a waiting text go out now?
#[derive(Debug, PartialEq, Eq)]
pub enum Out {
    Live,
    /// not now, it may change by itself (why, in plain words)
    Wait(&'static str),
    /// never on this link as it is: the text is taken out of the outbox
    Stop(&'static str),
}

impl Link {
    fn ours_on(&self) -> bool {
        self.our_send || self.our_recv
    }
    fn theirs_on(&self) -> bool {
        self.their_send || self.their_recv
    }
    /// Both workspaces are named and both admins switched something on.
    pub fn agreed(&self) -> bool {
        self.local_ws.is_some() && self.remote_ws.is_some() && self.ours_on() && self.theirs_on()
    }
    /// The partner has our newest choice.
    fn told(&self) -> bool {
        self.told_ver == self.our_ver
    }
}

/// Our workspace is there, linked to the relay, and still has the signing key the link was made with.
fn local_ok(c: &Connection, l: &Link) -> bool {
    let Some(ws) = &l.local_ws else { return false };
    store::ws_exists(c, ws)
        && !crate::idle::unlinked(c, ws)
        && signgate::usable_key(c, ws).is_ok_and(|k| URL_SAFE_NO_PAD.encode(k) == l.local_key)
}

pub fn out_state(c: &Connection, p: &Row, l: &Link) -> Out {
    if p.state != "active" {
        return Out::Stop("the partner was removed");
    }
    if l.remote_ws.is_none() {
        return Out::Stop("the other admin has not answered this link yet");
    }
    if !l.our_send {
        return Out::Stop("your admin switched this link off");
    }
    if !local_ok(c, l) {
        return Out::Stop("this workspace has a new key: your admin must share it again");
    }
    if p.paused_us || p.paused_them {
        return Out::Wait("the partnership is paused");
    }
    if !l.their_recv {
        return Out::Wait("the other admin does not let texts in on this link");
    }
    if !l.told() {
        return Out::Wait("their relay does not know your admin's newest choice yet");
    }
    Out::Live
}

/// May their workspace send on this link? Only our own row decides (the partner's state was checked for the call).
fn in_ok(c: &Connection, l: &Link) -> bool {
    l.our_recv
        && l.their_send
        && l.remote_ws.is_some()
        && l.local_ws
            .as_deref()
            .is_some_and(|w| store::ws_exists(c, w) && !crate::idle::unlinked(c, w))
}

/// The links between these two workspaces over partners that are not removed; an agreed one first.
fn between(
    c: &Connection,
    app_key: &crate::crypto::Key,
    local: &str,
    remote: &str,
) -> rusqlite::Result<Vec<(Row, Link)>> {
    let mut out = vec![];
    for l in query(c, "local_ws=?1 AND remote_ws=?2", params![local, remote])? {
        if let Some(p) =
            partners::get_row(c, app_key, &l.partner_id)?.filter(|p| p.state != "removed")
        {
            out.push((p, l));
        }
    }
    out.sort_by_key(|(_, l)| !l.agreed());
    Ok(out)
}

fn partner_name(p: &Row) -> String {
    p.card
        .as_ref()
        .map(|c| c.name.clone())
        .unwrap_or_else(|| "Partner".into())
}

/// The name our workspace sees: "Acme AG · Procurement".
fn shown_name(p: &Row, l: &Link) -> String {
    format!("{} · {}", partner_name(p), l.remote_name)
}

/// The directory entries (workspaces.schema.json) of the partner workspaces linked to `me`.
pub fn directory(
    c: &Connection,
    key: &crate::crypto::Key,
    me: &str,
) -> rusqlite::Result<Vec<Value>> {
    let mut seen = std::collections::HashSet::new();
    let mut out = vec![];
    for l in query(c, "local_ws=?1 AND remote_ws IS NOT NULL", [me])? {
        let Some(p) = partners::get_row(c, key, &l.partner_id)?.filter(|p| p.state == "active")
        else {
            continue;
        };
        let remote = l.remote_ws.clone().unwrap_or_default();
        if !l.agreed() || !seen.insert(remote.clone()) {
            continue;
        }
        let paused = p.paused_us || p.paused_them;
        let can =
            |text: bool| json!({"text": text, "files": false, "delegate": false, "start": false});
        let kid = msgsig::b64url_decode_strict(&l.remote_key)
            .map(|k| msgsig::key_id(&k))
            .unwrap_or_default();
        out.push(json!({
            "id": remote, "name": shown_name(&p, &l), "description": "", "tags": [],
            "online": false, "last_seen": null,
            "can_send": can(out_state(c, &p, &l) == Out::Live),
            "accepts_from": can(!paused && in_ok(c, &l)),
            "signing_key": {"alg": "ed25519", "public_key": l.remote_key, "key_id": kid, "registered_at": null},
            "signing_key_state": {"state": "active", "pending_change": false},
            "partner": {"name": partner_name(&p), "relay_id": p.relay_id},
        }));
    }
    Ok(out)
}

/// Tell our workspaces linked over this partner that their directory changed.
pub fn hint(app: &AppState, c: &Connection, partner_id: &str) -> rusqlite::Result<()> {
    let ws: Vec<String> = of_partner(c, partner_id)?
        .into_iter()
        .filter(|l| l.remote_ws.is_some())
        .filter_map(|l| l.local_ws)
        .collect();
    if !ws.is_empty() {
        store::bump_and_hint(c, &app.key, &ws)?;
        app.notify.notify_waiters();
    }
    Ok(())
}

// ------------------------------------------------------------------ a text to a partner

/// A plain text a partner may get: `None` = fine, else why not.
fn not_plain(m: &Map<String, Value>) -> Option<&'static str> {
    if m.get("type").and_then(Value::as_str) != Some("text") || m.contains_key("files") {
        return Some("Only texts can go to a partner's workspace, no files, questions or tasks.");
    }
    let body = m.get("body").and_then(Value::as_object)?;
    if body.keys().any(|k| !BODY_FIELDS.contains(&k.as_str())) {
        return Some("Only plain texts can go to a partner's workspace, without what your ticket is about. Update orch and send it again.");
    }
    if body.get("update").is_some_and(|u| u.get("title").is_some()) {
        return Some("The title of your ticket does not go to a partner's workspace. Update orch and send it again.");
    }
    None
}

/// `POST /v1/messages` to a partner's workspace. None = `to` is no partner workspace linked to `me` (the usual rules
/// go on). Some(partner id) = the message and its outbox row are stored; the caller wakes the pusher.
pub(crate) fn send(
    app: &AppState,
    c: &Connection,
    me: &str,
    msg: &Value,
    gate: &signgate::Gate,
    digest: &str,
    taken: &crate::api::IdUse,
) -> Res<Option<String>> {
    let to = msg["to"].as_str().unwrap_or("");
    if !valid_id(to, "ws_", 10) || store::ws_exists(c, to) {
        return Ok(None);
    }
    let Some((p, l)) = between(c, &app.key, me, to)?.into_iter().next() else {
        return Ok(None);
    };
    let name = shown_name(&p, &l);
    match out_state(c, &p, &l) {
        Out::Live => {}
        Out::Wait(why) | Out::Stop(why) => {
            return Err(not_allowed(format!("Not sent to {name}: {why}.")))
        }
    }
    let signgate::Gate::Signed {
        envelope,
        digest: signed_digest,
    } = gate
    else {
        return Err(refuse(
            StatusCode::UNPROCESSABLE_ENTITY,
            "missing_signature",
            "A text to a partner's workspace must be signed. Update orch and send it again.",
        ));
    };
    if let Some(why) = msg.as_object().and_then(not_plain) {
        return Err(not_allowed(why));
    }
    // ORCH-4843: said only once the text passed the partner path's own checks
    taken.refuse_other()?;
    let mut stored = msg.clone();
    stored["envelope"] = envelope.clone();
    let tx = c.unchecked_transaction()?;
    store::insert_message(&tx, &app.key, &stored, digest)?;
    signgate::mark(&tx, msg["id"].as_str().unwrap_or(""), signed_digest)?;
    fed::queue_in(app, &tx, &p, &l, msg["id"].as_str().unwrap_or(""), envelope)?;
    tx.commit()?;
    Ok(Some(p.id))
}

// ------------------------------------------------------------------ a text from a partner

pub enum Got {
    /// checked: the message to store, the digests, and its link
    Take {
        msg: Value,
        signed_digest: String,
        link: String,
    },
    Duplicate,
    Busy,
    Refused(&'static str),
}

/// Check an opened item (its addresses already name the partner's relay and ours) against our link.
pub fn receive(
    c: &Connection,
    p: &Row,
    item: &Map<String, Value>,
    now_ms: i64,
) -> rusqlite::Result<Got> {
    let ws = |k: &str| {
        item[k]
            .as_str()
            .and_then(|a| a.split_once('@'))
            .map(|(w, _)| w.to_string())
            .unwrap_or_default()
    };
    let (from, to) = (ws("from"), ws("to"));
    // unknown, off and one-sided are one answer, so a partner learns nothing about our workspaces
    let link = query(
        c,
        "partner_id=?1 AND remote_ws=?2 AND local_ws=?3",
        params![p.id, from, to],
    )?
    .into_iter()
    .find(|l| in_ok(c, l));
    let Some(link) = link else {
        return Ok(Got::Refused("no_link"));
    };
    let Some(key) = msgsig::b64url_decode_strict(&link.remote_key).and_then(|k| k.try_into().ok())
    else {
        return Ok(Got::Refused("no_link"));
    };
    let v = match msgsig::verify(&item["envelope"], "msg", &[(from.clone(), key)]) {
        Ok(v) => v,
        Err(e) => return Ok(Got::Refused(e.code())),
    };
    let m = &v.msg;
    if m["to"].as_str() != Some(to.as_str()) {
        return Ok(Got::Refused("wrong_address"));
    }
    let created = m["created_ms"].as_i64().unwrap_or(0);
    if created < now_ms - fed::ITEM_MAX_AGE_MS || created > now_ms + fed::CALL_SKEW_S * 1000 {
        return Ok(Got::Refused("too_old"));
    }
    if not_plain(m).is_some() {
        return Ok(Got::Refused("not_allowed"));
    }
    let mut msg = json!({"schema": "orch.msg/1", "id": m["id"], "from": from, "to": to, "type": "text",
        "created_at": fmt_time(created / 1000), "body": m["body"]});
    for k in ["ticket", "reply_to"] {
        if let Some(x) = m.get(k) {
            msg[k] = x.clone();
        }
    }
    if rules::validate_schema(&msg).is_err() || rules::check_update_title(&msg).is_err() {
        return Ok(Got::Refused("not_allowed"));
    }
    let signed_digest = sha256_hex(&v.signed);
    // also in our own line per received text: a clean-up of messages never opens a replay
    let old: Option<Option<String>> = c
        .query_row(
            "SELECT sig_digest FROM messages WHERE id=?1 UNION ALL SELECT digest FROM fed_inbox WHERE msg_id=?1",
            [m["id"].as_str()],
            |r| r.get(0),
        )
        .optional()?;
    if let Some(old) = old {
        return Ok(if old.as_deref() == Some(signed_digest.as_str()) {
            Got::Duplicate
        } else {
            Got::Refused("replayed")
        });
    }
    let (of_link, of_partner): (i64, i64) = c.query_row(
        "SELECT COALESCE(SUM(link=?2),0), COUNT(*) FROM fed_inbox WHERE partner_id=?1 AND received_at>?3",
        params![p.id, link.id, now() - 86400],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    if of_link >= TEXTS_PER_LINK_DAY || of_partner >= TEXTS_PER_PARTNER_DAY {
        return Ok(Got::Busy);
    }
    msg["envelope"] = item["envelope"].clone();
    Ok(Got::Take {
        msg,
        signed_digest,
        link: link.id,
    })
}

// ------------------------------------------------------------------ the partner's statement: POST /fed/v1/link

fn flag(m: &Map<String, Value>, k: &str) -> Option<bool> {
    match m[k].as_str() {
        Some("") => Some(false),
        Some("text") => Some(true),
        _ => None,
    }
}

struct Stmt {
    id: String,
    ver: i64,
    ws: String,
    name: String,
    key: String,
    peer: String,
    send: bool,
    recv: bool,
}

/// The field rules of a link statement (section 10.1).
fn read_fields(m: &Map<String, Value>) -> Option<Stmt> {
    let s = |k: &str| m[k].as_str().unwrap_or("").to_string();
    let st = Stmt {
        id: s("link_id"),
        ver: m["ver"].as_i64()?,
        ws: s("ws"),
        name: s("ws_name"),
        key: s("ws_key"),
        peer: s("peer_ws"),
        send: flag(m, "send")?,
        recv: flag(m, "recv")?,
    };
    let ws_ok = |w: &str| valid_id(w, "ws_", 10);
    let who_ok = if st.ws.is_empty() {
        // a decline: no workspace, nothing passes
        st.name.is_empty() && st.key.is_empty() && !st.send && !st.recv
    } else {
        ws_ok(&st.ws)
            && store::valid_ws_name(&st.name).is_ok_and(|n| n == st.name)
            && crate::signkeys::parse_public(&st.key).is_ok_and(|k| msgsig::registration_key_ok(&k))
    };
    let ok = valid_id(&st.id, "fl_", 20)
        && who_ok
        && (st.peer.is_empty() || ws_ok(&st.peer))
        && st.ver >= 1
        && st.ver <= m["created_ms"].as_i64()?;
    ok.then_some(st)
}

/// Is this workspace id one of ours, or answered for under another partner that is not removed?
fn id_taken(c: &Connection, partner_id: &str, ws: &str) -> rusqlite::Result<bool> {
    Ok(store::ws_exists(c, ws)
        || c.query_row(
            "SELECT EXISTS(SELECT 1 FROM fed_links l JOIN partners p ON p.id=l.partner_id WHERE l.remote_ws=?1
             AND l.partner_id!=?2 AND l.local_ws IS NOT NULL AND p.state!='removed')",
            params![ws, partner_id],
            |r| r.get(0),
        )?)
}

/// Another link with this partner already joins the same two workspaces.
fn pair_linked(c: &Connection, l: &Link, local: &str, remote: &str) -> rusqlite::Result<bool> {
    Ok(query(
        c,
        "partner_id=?1 AND local_ws=?2 AND remote_ws=?3 AND id!=?4",
        params![l.partner_id, local, remote, l.id],
    )?
    .iter()
    .any(Link::agreed))
}

fn save(c: &Connection, l: &Link) -> rusqlite::Result<()> {
    c.execute(
        "INSERT OR REPLACE INTO fed_links(partner_id, id, mine, local_ws, local_name, local_key, our_send, our_recv,
            our_ver, told_ver, refused, remote_ws, remote_name, remote_key, their_send, their_recv, their_ver,
            declined, created_at) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14,?15,?16,?17,?18,?19)",
        params![
            l.partner_id,
            l.id,
            l.mine,
            l.local_ws,
            l.local_name,
            l.local_key,
            l.our_send,
            l.our_recv,
            l.our_ver,
            l.told_ver,
            l.refused,
            l.remote_ws,
            l.remote_name,
            l.remote_key,
            l.their_send,
            l.their_recv,
            l.their_ver,
            l.declined,
            l.created_at
        ],
    )?;
    Ok(())
}

fn blank(partner_id: &str, id: &str, mine: bool) -> Link {
    Link {
        partner_id: partner_id.into(),
        id: id.into(),
        mine,
        local_ws: None,
        local_name: String::new(),
        local_key: String::new(),
        our_send: false,
        our_recv: false,
        our_ver: 0,
        told_ver: 0,
        refused: None,
        remote_ws: None,
        remote_name: String::new(),
        remote_key: String::new(),
        their_send: false,
        their_recv: false,
        their_ver: 0,
        declined: false,
        created_at: now(),
    }
}

/// Apply a checked statement; Err = the refusal code.
fn take(c: &Connection, p: &Row, st: Stmt) -> rusqlite::Result<Result<(), &'static str>> {
    let mut l = match get(c, &p.id, &st.id)? {
        Some(l) => l,
        None => {
            if !st.peer.is_empty() || st.ws.is_empty() {
                return Ok(Err("unknown_link"));
            }
            let (all, open): (i64, i64) = c.query_row(
                "SELECT COUNT(*), COALESCE(SUM(local_ws IS NULL),0) FROM fed_links WHERE partner_id=?1",
                [&p.id],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )?;
            if all >= MAX_LINKS || open >= MAX_OFFERS {
                return Ok(Err("too_many"));
            }
            blank(&p.id, &st.id, false)
        }
    };
    let same = l.remote_ws.as_deref().unwrap_or("") == st.ws
        && l.remote_key == st.key
        && l.remote_name == st.name
        && (l.their_send, l.their_recv) == (st.send, st.recv);
    if st.ver < l.their_ver || (st.ver == l.their_ver && !same) {
        return Ok(Err("stale"));
    }
    if st.ver == l.their_ver {
        return Ok(Ok(())); // the same statement again: its answer was lost
    }
    if !st.peer.is_empty() && l.local_ws.as_deref() != Some(st.peer.as_str()) {
        return Ok(Err("fixed"));
    }
    if st.ws.is_empty() {
        // they declined our offer, or never picked a workspace
        if l.remote_ws.is_some() {
            return Ok(Err("fixed"));
        }
        l.declined = true;
    } else {
        match &l.remote_ws {
            Some(w) if *w != st.ws || l.remote_key != st.key => return Ok(Err("fixed")),
            Some(_) => {}
            // an answer to our offer must name the workspace we shared
            None if l.mine && st.peer.is_empty() => return Ok(Err("fixed")),
            None => {}
        }
        if let Some(local) = &l.local_ws {
            if id_taken(c, &p.id, &st.ws)? {
                return Ok(Err("id_taken"));
            }
            if (st.send || st.recv) && l.ours_on() && pair_linked(c, &l, local, &st.ws)? {
                return Ok(Err("pair_linked"));
            }
        }
        l.remote_ws = Some(st.ws);
        l.remote_name = st.name;
        l.remote_key = st.key;
        l.declined = false;
    }
    l.their_send = st.send;
    l.their_recv = st.recv;
    l.their_ver = st.ver;
    save(c, &l)?;
    Ok(Ok(()))
}

pub async fn link_note(State(app): State<AppState>, body: Bytes) -> Res<Json<Value>> {
    let partner = {
        let c = app.db.lock().unwrap();
        let (p, m) =
            partners::partner_statement(&app, &c, &body, "link", "relay-link", &LINK_FIELDS)?;
        let no = |status, code: &'static str, m: &str| {
            partners::log(&c, Some(&p.id), "in", "link", "refused", code);
            Err(refuse(status, code, m))
        };
        if p.state != "active" {
            return no(
                StatusCode::CONFLICT,
                "wrong_state",
                "Both admins have not confirmed yet.",
            );
        }
        let Some(st) = read_fields(&m) else {
            return no(
                StatusCode::UNPROCESSABLE_ENTITY,
                "bad_field",
                "The link does not follow the contract.",
            );
        };
        let tx = c.unchecked_transaction()?;
        if let Err(code) = take(&tx, &p, st)? {
            drop(tx);
            return no(
                StatusCode::CONFLICT,
                code,
                "This link statement cannot be taken.",
            );
        }
        partners::log(&tx, Some(&p.id), "in", "link", "ok", "");
        hint(&app, &tx, &p.id)?;
        tx.commit()?;
        p.id
    };
    app.notify.notify_waiters();
    fed::wake(&app, &partner);
    Ok(Json(json!({"ok": true})))
}

// ------------------------------------------------------------------ our statement

fn statement(me: &Me, p: &Row, l: &Link) -> Value {
    let on = |b: bool| if b { "text" } else { "" };
    let v = json!({"v": 1, "type": "relay-link", "conn_id": p.conn_id, "from_relay": me.relay_id,
        "to_relay": p.relay_id, "link_id": l.id, "ver": l.our_ver,
        "ws": l.local_ws.as_deref().unwrap_or(""), "ws_name": l.local_name, "ws_key": l.local_key,
        "peer_ws": l.remote_ws.as_deref().filter(|_| l.local_ws.is_some()).unwrap_or(""),
        "send": on(l.our_send), "recv": on(l.our_recv), "created_ms": partners::now_ms().max(l.our_ver)});
    let b = partners::compact(&LINK_FIELDS, &v);
    json!({"link": URL_SAFE_NO_PAD.encode(&b), "sig": partners::sign(me, "relay-link", &b)})
}

/// Send our newest choice of a link; true when their relay took it.
async fn tell(app: &AppState, partner_id: &str, id: &str) -> bool {
    let (origin, body, ver) = {
        let c = app.db.lock().unwrap();
        let (Ok(me), Ok(Some(p)), Ok(Some(l))) = (
            partners::me(app, &c),
            partners::get_row(&c, &app.key, partner_id),
            get(&c, partner_id, id),
        ) else {
            return false;
        };
        let Some(origin) = p.card.as_ref().map(|c| c.origin.clone()) else {
            return false;
        };
        (origin, statement(&me, &p, &l), l.our_ver)
    };
    let res = partners::post_to(&origin, LINK_PATH, &body).await;
    let c = app.db.lock().unwrap();
    let (ok, why, last) = match &res {
        Ok((200, _)) => (true, String::new(), None),
        Ok((s, v)) => {
            let code = partners::peer_code(v);
            let last = (matches!(*s, 409 | 422) && FINAL.contains(&code)).then(|| code.to_string());
            (false, format!("their relay refused it ({s} {code})"), last)
        }
        Err(e) => (false, e.clone(), None),
    };
    // only for the choice that was sent: the admin may have made a newer one meanwhile
    let _ = if ok {
        c.execute(
            "UPDATE fed_links SET told_ver=?3, refused=NULL WHERE partner_id=?1 AND id=?2 AND our_ver=?3",
            params![partner_id, id, ver],
        )
    } else {
        c.execute(
            "UPDATE fed_links SET refused=?4 WHERE partner_id=?1 AND id=?2 AND our_ver=?3",
            params![partner_id, id, ver, last],
        )
    };
    partners::log(
        &c,
        Some(partner_id),
        "out",
        "link",
        if ok { "ok" } else { "failed" },
        &why,
    );
    if ok {
        let _ = c.execute(
            "UPDATE partners SET last_ok_at=?2, last_fail=NULL WHERE id=?1 AND state='active'",
            params![partner_id, now()],
        );
        if let Err(e) = hint(app, &c, partner_id) {
            tracing::warn!("partner link hint: {e}");
        }
        drop(c);
        fed::wake(app, partner_id);
    }
    ok
}

/// Send again every choice a connected partner has not taken yet (the idle loop); a link whose workspace was deleted
/// here is switched off first.
pub async fn retry(app: &AppState) {
    let due: Vec<(String, String)> = {
        let c = app.db.lock().unwrap();
        let r = c
            .execute(
                "UPDATE fed_links SET our_send=0, our_recv=0, refused=NULL, our_ver=MAX(?1, our_ver+1)
                 WHERE (our_send OR our_recv) AND local_ws IS NOT NULL AND local_ws NOT IN (SELECT id FROM workspaces)",
                [partners::now_ms()],
            )
            .and_then(|_| {
                c.prepare(
                    "SELECT l.partner_id, l.id FROM fed_links l JOIN partners p ON p.id=l.partner_id
                     WHERE p.state='active' AND l.told_ver<l.our_ver AND l.refused IS NULL",
                )?
                .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
                .collect()
            });
        r.unwrap_or_else(|e: rusqlite::Error| {
            tracing::warn!("partner links: {e}");
            vec![]
        })
    };
    // partners side by side, and one that does not answer is left alone until the next round
    let mut of: std::collections::BTreeMap<String, Vec<String>> = Default::default();
    for (p, l) in due {
        of.entry(p).or_default().push(l);
    }
    futures_util::future::join_all(of.iter().map(|(p, links)| async move {
        for l in links {
            if !tell(app, p, l).await {
                break;
            }
        }
    }))
    .await;
}

/// Offers nobody answered in 14 days end on both sides.
pub fn sweep(c: &Connection) -> rusqlite::Result<()> {
    c.execute(
        "DELETE FROM fed_links WHERE (local_ws IS NULL OR remote_ws IS NULL) AND created_at<?1",
        [now() - OFFER_KEEP_S],
    )?;
    Ok(())
}

// ------------------------------------------------------------------ admin

fn state_word(c: &Connection, p: &Row, l: &Link) -> &'static str {
    if l.local_ws.is_none() {
        "offer"
    } else if l.declined {
        "declined"
    } else if l.refused.is_some() {
        "refused"
    } else if !l.ours_on() {
        "off"
    } else if !local_ok(c, l) {
        "key_changed"
    } else if l.remote_ws.is_none() {
        "waiting_them"
    } else if !l.theirs_on() {
        "off_them"
    } else if (l.our_send && l.their_recv) || (l.our_recv && l.their_send) {
        if l.told() && !p.paused_us && !p.paused_them {
            "live"
        } else {
            "waiting"
        }
    } else {
        "nothing_passes"
    }
}

/// How many offers of a connected partner wait for our admin's answer.
pub fn offers(c: &Connection, p: &Row) -> rusqlite::Result<i64> {
    if p.state != "active" {
        return Ok(0);
    }
    c.query_row(
        "SELECT COUNT(*) FROM fed_links WHERE partner_id=?1 AND local_ws IS NULL AND our_ver=0
         AND (their_send OR their_recv)",
        [&p.id],
        |r| r.get(0),
    )
}

/// The links of a partner for its admin page. Offers the partner took back and ones we declined are left out.
pub fn list_json(c: &Connection, p: &Row) -> rusqlite::Result<Vec<Value>> {
    let mut out = vec![];
    for l in of_partner(c, &p.id)? {
        if l.local_ws.is_none() && (l.our_ver > 0 || !l.theirs_on()) {
            continue;
        }
        // the same workspace was linked under another partner before: the admin should know it moved
        let before: Vec<String> = c
            .prepare(
                "SELECT DISTINCT p.id FROM fed_links l JOIN partners p ON p.id=l.partner_id
                 WHERE l.remote_ws=?1 AND l.partner_id!=?2 AND l.local_ws IS NOT NULL AND p.sign_key!=?3",
            )?
            .query_map(
                params![l.remote_ws, p.id, p.sign_key.to_vec()],
                |r| r.get(0),
            )?
            .collect::<Result<_, _>>()?;
        let local = l.local_ws.as_ref().map(|w| {
            json!({"id": w, "name": store::ws_name(c, w).unwrap_or_else(|| l.local_name.clone())})
        });
        let remote = l
            .remote_ws
            .as_ref()
            .map(|w| json!({"id": w, "name": l.remote_name}));
        out.push(json!({
            "id": l.id, "mine": l.mine, "ours": local, "theirs": remote,
            "send": l.our_send, "receive": l.our_recv, "their_send": l.their_send, "their_receive": l.their_recv,
            "passes_out": l.our_send && l.their_recv, "passes_in": l.our_recv && l.their_send,
            "state": state_word(c, p, &l), "refused": l.refused, "linked_before": !before.is_empty(),
        }));
    }
    Ok(out)
}

/// `POST /admin/api/partners/:id/links` `{workspace, send, receive}`: share a workspace (an offer).
pub async fn admin_share(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    crate::auth::admin(&app, &h)?;
    let v = change(&app, &id, None, &body).await?;
    Ok((StatusCode::CREATED, Json(v)))
}

/// `POST /admin/api/partners/:id/links/:link` `{workspace?, send, receive}`: answer an offer (with a workspace of
/// ours), change what passes, or switch off (both false; for an offer that is a no).
pub async fn admin_change(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((id, link)): Path<(String, String)>,
    body: Bytes,
) -> Res<Json<Value>> {
    crate::auth::admin(&app, &h)?;
    Ok(Json(change(&app, &id, Some(&link), &body).await?))
}

async fn change(app: &AppState, partner_id: &str, link: Option<&str>, body: &Bytes) -> Res<Value> {
    let b = crate::api::parse_body(body)?;
    let on = |k: &str| {
        b[k].as_bool()
            .ok_or_else(|| invalid(format!("`{k}` is true or false.")))
    };
    let (send, recv) = (on("send")?, on("receive")?);
    let id = {
        let c = app.db.lock().unwrap();
        let p = partners::get_row(&c, &app.key, partner_id)?
            .ok_or_else(|| not_found("No such partner."))?;
        if p.state != "active" {
            return Err(conflict(
                "Links need a connected partner: both admins confirm the codes first.",
            ));
        }
        partners::me(app, &c)?; // without our keys nothing can be told
        let mut l = match link {
            Some(id) => get(&c, partner_id, id)?.ok_or_else(|| not_found("No such link."))?,
            None => {
                let n: i64 = c.query_row(
                    "SELECT COUNT(*) FROM fed_links WHERE partner_id=?1",
                    [partner_id],
                    |r| r.get(0),
                )?;
                if n >= MAX_LINKS {
                    return Err(conflict(
                        "This partner has 100 links, the most there can be.",
                    ));
                }
                blank(partner_id, &rand_id("fl_", 20), true)
            }
        };
        let off = !send && !recv;
        if l.local_ws.is_none() && !off {
            let ws = b["workspace"].as_str().unwrap_or("");
            let name =
                store::ws_name(&c, ws).ok_or_else(|| invalid("Pick one of your workspaces."))?;
            if crate::idle::unlinked(&c, ws) {
                return Err(conflict(crate::idle::unlinked_refusal(&c, ws)));
            }
            let key = signgate::usable_key(&c, ws).map_err(|_| {
                conflict(format!(
                    "{name} has no usable signing key yet. It gets one when it connects with a current orch."
                ))
            })?;
            l.local_name = store::valid_ws_name(&name).map_err(conflict)?;
            l.local_ws = Some(ws.to_string());
            l.local_key = URL_SAFE_NO_PAD.encode(key);
        } else if b["workspace"]
            .as_str()
            .is_some_and(|w| l.local_ws.as_deref().is_some_and(|x| x != w))
        {
            return Err(conflict(
                "The workspaces of a link never change. Switch it off and share the other one.",
            ));
        }
        if link.is_none() && off {
            return Err(invalid("Choose at least one direction."));
        }
        if !off {
            if !local_ok(&c, &l) {
                return Err(conflict(
                    "This workspace has a new key or left the relay. Switch the link off and share it again.",
                ));
            }
            if let (Some(local), Some(remote)) = (&l.local_ws, &l.remote_ws) {
                if id_taken(&c, partner_id, remote)? {
                    return Err(conflict(
                        "Their workspace's id is already in use here or with another partner. Ask their admin to share another workspace.",
                    ));
                }
                if pair_linked(&c, &l, local, remote)? {
                    return Err(conflict("These two workspaces are already linked."));
                }
            }
        }
        l.our_send = send;
        l.our_recv = recv;
        l.our_ver = partners::now_ms().max(l.our_ver + 1);
        l.refused = None;
        let tx = c.unchecked_transaction()?;
        save(&tx, &l)?;
        let what = match (send, recv) {
            (true, true) => "both ways",
            (true, false) => "we send",
            (false, true) => "we receive",
            (false, false) => "off",
        };
        partners::log(&tx, Some(partner_id), "admin", "link", "ok", what);
        hint(app, &tx, partner_id)?;
        tx.commit()?;
        l.id
    };
    app.notify.notify_waiters();
    let told = tell(app, partner_id, &id).await;
    fed::wake(app, partner_id); // texts of a link just switched off are taken out now
    let c = app.db.lock().unwrap();
    let p = partners::get_row(&c, &app.key, partner_id)?.ok_or_else(|| internal("row gone"))?;
    let mut v = list_json(&c, &p)?
        .into_iter()
        .find(|x| x["id"] == id.as_str())
        .unwrap_or_else(|| json!({"id": id, "state": "declined"}));
    v["told"] = told.into();
    Ok(v)
}
