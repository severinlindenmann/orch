//! SQLite schema and the small helpers every module shares.
use crate::crypto::{self, Key};
use crate::util::*;
use rusqlite::{params, Connection, OptionalExtension, Row};
use serde_json::{json, Map, Value};
use std::path::Path;

pub const RETENTION_SECS: i64 = 90 * 24 * 3600;
pub const ONLINE_SECS: i64 = 120;

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
        INSERT OR IGNORE INTO meta(k,v) VALUES('version','1');
        CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL,
            tags TEXT NOT NULL, token_hash TEXT NOT NULL, created_at INTEGER NOT NULL, last_seen INTEGER,
            description_by TEXT NOT NULL DEFAULT 'workspace', tags_by TEXT NOT NULL DEFAULT 'workspace',
            pending_description TEXT, pending_tags TEXT, pending_at INTEGER, pending_rev TEXT);
        CREATE TABLE IF NOT EXISTS phones(id TEXT PRIMARY KEY, name TEXT NOT NULL, workspaces TEXT NOT NULL,
            token_hash TEXT, apns_token TEXT, sandbox INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, last_seen INTEGER);
        CREATE TABLE IF NOT EXISTS pair_codes(hash TEXT PRIMARY KEY, phone_id TEXT NOT NULL, expires_at INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS rules(from_id TEXT NOT NULL, to_id TEXT NOT NULL, text INTEGER NOT NULL, files INTEGER NOT NULL,
            delegate INTEGER NOT NULL, start INTEGER NOT NULL, PRIMARY KEY(from_id,to_id));
        CREATE TABLE IF NOT EXISTS messages(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, from_addr TEXT NOT NULL,
            to_addr TEXT NOT NULL, type TEXT NOT NULL, created_at TEXT NOT NULL, ticket TEXT, reply_to TEXT, blob_id TEXT,
            digest TEXT NOT NULL, payload BLOB NOT NULL, stored_at INTEGER NOT NULL, acked_at INTEGER);
        CREATE INDEX IF NOT EXISTS msg_to ON messages(to_addr, acked_at);
        CREATE INDEX IF NOT EXISTS msg_reply ON messages(reply_to);
        CREATE INDEX IF NOT EXISTS msg_ticket ON messages(ticket, seq) WHERE ticket IS NOT NULL;
        CREATE INDEX IF NOT EXISTS msg_blob ON messages(blob_id);
        CREATE INDEX IF NOT EXISTS msg_stored ON messages(stored_at);
        DROP INDEX IF EXISTS msg_text_to;
        DROP INDEX IF EXISTS msg_text_from;
        CREATE INDEX IF NOT EXISTS msg_type_to_from ON messages(type, to_addr, from_addr, seq);
        CREATE INDEX IF NOT EXISTS msg_type_from_to ON messages(type, from_addr, to_addr, seq);
        CREATE TABLE IF NOT EXISTS question_taken_back(question_id TEXT PRIMARY KEY, msg_id TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS view_blobs(blob_id TEXT NOT NULL, msg_id TEXT NOT NULL, PRIMARY KEY(blob_id, msg_id));
        CREATE TABLE IF NOT EXISTS blobs(id TEXT PRIMARY KEY, uploader TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL, created_at INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS blob_uploader ON blobs(uploader, created_at, size);
        CREATE INDEX IF NOT EXISTS msg_from ON messages(from_addr);
        CREATE TABLE IF NOT EXISTS webhooks(id TEXT PRIMARY KEY, workspace TEXT NOT NULL, mode TEXT NOT NULL, ticket TEXT,
            token_hash TEXT NOT NULL, created_at INTEGER NOT NULL, last_call_at INTEGER, used INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS phone_mutes(phone TEXT NOT NULL, ws TEXT NOT NULL, until INTEGER NOT NULL, PRIMARY KEY(phone, ws));
        CREATE TABLE IF NOT EXISTS phone_mute_all(phone TEXT PRIMARY KEY, until INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS phone_group_mutes(phone TEXT NOT NULL, host TEXT NOT NULL, grp TEXT NOT NULL, until INTEGER NOT NULL, PRIMARY KEY(phone, host, grp));
        CREATE TABLE IF NOT EXISTS phone_settings(phone TEXT PRIMARY KEY, speak TEXT NOT NULL DEFAULT 'auto',
            swiss_german INTEGER NOT NULL DEFAULT 0, tts_cap_usd REAL NOT NULL DEFAULT 10,
            tts_used_usd REAL NOT NULL DEFAULT 0, tts_month TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS phone_client_ids(phone TEXT NOT NULL, client_id TEXT NOT NULL, msg_id TEXT NOT NULL, PRIMARY KEY(phone, client_id));
        CREATE TABLE IF NOT EXISTS phone_blobs(blob_id TEXT NOT NULL, msg_id TEXT NOT NULL, PRIMARY KEY(blob_id, msg_id));
        CREATE TABLE IF NOT EXISTS skills(name TEXT PRIMARY KEY, version INTEGER NOT NULL, files BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS mcp(name TEXT PRIMARY KEY, config BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS creds(name TEXT PRIMARY KEY, value BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS assign(ws TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY(ws,kind,name));
        CREATE TABLE IF NOT EXISTS problems(id TEXT PRIMARY KEY, ref TEXT NOT NULL, from_ws TEXT NOT NULL, from_name TEXT NOT NULL,
            created_at TEXT NOT NULL, shared_at INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'new', taken_by TEXT, taken_by_name TEXT,
            blob_id TEXT NOT NULL, files INTEGER NOT NULL, attachments INTEGER NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
            data BLOB NOT NULL, UNIQUE(from_ws, ref));
        CREATE TABLE IF NOT EXISTS problem_readers(ws TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS gone_events(h TEXT PRIMARY KEY, seq INTEGER NOT NULL, at INTEGER NOT NULL);",
    )?;
    // Older databases: add the profile columns (ignore "duplicate column"). Existing rows count as written by the workspace.
    for col in [
        "description_by TEXT NOT NULL DEFAULT 'workspace'",
        "tags_by TEXT NOT NULL DEFAULT 'workspace'",
        "pending_description TEXT",
        "pending_tags TEXT",
        "pending_at INTEGER",
        "pending_rev TEXT",
        // Mobile mode (gone since ORCH-2836): the columns stay, nothing reads them (forward-only schema)
        "mm_on INTEGER NOT NULL DEFAULT 0",
        "mm_since TEXT",
        "mm_ends_at TEXT",
        "mm_machine TEXT",
        "mm_unreach INTEGER NOT NULL DEFAULT 0",
        "mm_last_ended_push INTEGER",
        "mm_heartbeats TEXT NOT NULL DEFAULT '[]'",
        "icon TEXT",
        "color TEXT",
        "look_by TEXT",
        "look_hint_at INTEGER", // ORCH-4229: when its last look change told the others (one hint a minute)
        "sign_key TEXT",
        "sign_key_at INTEGER",
        // ORCH-2798: silent workspaces are unlinked (crate::idle)
        "idle_warned_at INTEGER",
        "unlinked_at INTEGER",
        "unlinked_hash TEXT", // ORCH-5605: the access key hash it had when it was unlinked
        "linked_at INTEGER",
        "orch_version TEXT",
        // ORCH-3183: when the workspace last sent the person's phones something on the old path (v1 to `phones`
        // or one phone) instead of the one feed; any item to `person` or a chat clears it
        "phone_old_path_at INTEGER",
        // ORCH-5923: what this workspace answers when a phone asks (JSON list, PATCH /v1/me `phone_asks`)
        "phone_asks TEXT",
    ] {
        add_column(c, "workspaces", col)?;
    }
    // When the phone paired (L3): broadcasts to `phones` from before are not shown to it.
    add_column(c, "phones", "paired_at INTEGER")?;
    // ORCH-2798: when the relay warned a silent phone (crate::idle); any contact clears it.
    add_column(c, "phones", "idle_warned_at INTEGER")?;
    // The orch version the device last said it runs (auth::client_version), for the admin page.
    add_column(c, "phones", "orch_version TEXT")?;
    // Browser sign-in (ORCH-1197): a device is a phone (the app) or a browser (the relay's own page).
    add_column(c, "phones", "kind TEXT NOT NULL DEFAULT 'phone'")?;
    // the sealed skill header (shared::skill_header); NULL for skills saved before it, read from the files then
    add_column(c, "skills", "head BLOB")?;
    crate::phonekeys::init(c)?;
    crate::pins::init(c)?;
    crate::phonespaces::init(c)?;
    crate::phonegate::init(c)?;
    crate::groups::init(c)?;
    crate::subs::init(c)?;
    crate::subs_seen::init(c)?;
    crate::signgate::init(c)?;
    crate::msgv2::init(c)?;
    crate::webhooks::init(c)?;
    crate::feed::init(c)?;
    crate::news::init(c)?;
    crate::idle::init(c)?;
    crate::signin::init(c)?;
    crate::webapp::init(c)?;
    crate::mac::init(c)?;
    crate::phonesignin::init(c)?;
    crate::reach::init(c)?;
    crate::places::init(c)?;
    crate::connect::init(c)?;
    crate::gateways::init(c)?;
    crate::mcpshared::init(c)?;
    // ORCH-4143: read-aloud use is the person's: it is kept with the person, so it still counts when the device
    // that used it is removed. Rows from before get their person while the device is still there.
    let _ = c.execute("ALTER TABLE phone_settings ADD COLUMN person TEXT", []);
    c.execute(
        "UPDATE phone_settings SET person=(SELECT p.person_id FROM phones p WHERE p.id=phone_settings.phone)
         WHERE person IS NULL AND tts_used_usd>0",
        [],
    )?;
    Ok(())
}

/// The version of the database layout this program knows (`PRAGMA user_version`, ORCH-5032). Raise it by one in
/// every release that adds a table, column or index, and add the new lines to `schema.txt`.
pub const SCHEMA: i64 = 6;

/// Stops before anything is changed when a newer program wrote the file (AGENTS R8.2): this one does not know
/// what the newer layout means. A file from before the number existed reads 0.
pub fn check_schema(c: &Connection) -> Result<(), String> {
    let found: i64 = c
        .query_row("PRAGMA user_version", [], |r| r.get(0))
        .map_err(start_error)?;
    if found > SCHEMA {
        return Err(format!(
            "This database was written by a newer orch-relay (schema {found}, this program knows {SCHEMA}): \
             install the newer version or restore the backup from before the update."
        ));
    }
    Ok(())
}

/// Writes the number, as the last step of a start that worked: the server updater puts the old program back when
/// the new one does not come up, and that one must still open the file.
pub fn write_schema(c: &Connection) -> rusqlite::Result<()> {
    c.pragma_update(None, "user_version", SCHEMA)
}

/// Adds a column an older database does not have yet (`col` = its name and type, as in `ALTER TABLE`). `true` when
/// it was added, `false` when it was already there. Every other outcome is an error that names the column
/// (ORCH-5032): a start that swallowed it left the server running without the column, and queries failed later
/// with "no such column".
pub fn add_column(c: &Connection, table: &str, col: &str) -> rusqlite::Result<bool> {
    let name = col.split_whitespace().next().unwrap_or(col);
    let named = |e: rusqlite::Error| match e {
        rusqlite::Error::SqliteFailure(code, why) => rusqlite::Error::SqliteFailure(
            code,
            Some(format!(
                "adding the column {table}.{name}: {}",
                why.unwrap_or_else(|| code.to_string())
            )),
        ),
        e => e,
    };
    let has: bool = c
        .query_row(
            "SELECT COUNT(*) FROM pragma_table_info(?1) WHERE name=?2",
            [table, name],
            |r| r.get::<_, i64>(0).map(|n| n > 0),
        )
        .map_err(named)?;
    if has {
        return Ok(false);
    }
    c.execute(&format!("ALTER TABLE {table} ADD COLUMN {col}"), [])
        .map_err(named)?;
    Ok(true)
}

/// What the start prints when the database could not be opened or brought to this version: one sentence with
/// what to do (AGENTS R8.4).
pub fn start_error(e: impl std::fmt::Display) -> String {
    format!(
        "The database could not be prepared for this version ({e}): check that the data folder can be written \
         and has free space, then start again."
    )
}

pub fn version(c: &Connection) -> i64 {
    c.query_row("SELECT v FROM meta WHERE k='version'", [], |r| {
        r.get::<_, String>(0)
    })
    .ok()
    .and_then(|v| v.parse().ok())
    .unwrap_or(1)
}

pub fn bump_version(c: &Connection) -> rusqlite::Result<i64> {
    let v = version(c) + 1;
    c.execute("UPDATE meta SET v=?1 WHERE k='version'", [v.to_string()])?;
    Ok(v)
}

// ---------- messages ----------

pub struct Msg {
    pub seq: i64,
    pub id: String,
    pub from: String,
    pub to: String,
    pub typ: String,
    pub created_at: String,
    pub ticket: Option<String>,
    pub reply_to: Option<String>,
    pub payload: Vec<u8>,
    pub acked: bool,
    /// When the receiver acked it (unix seconds).
    pub acked_at: Option<i64>,
}

pub const MSG_COLS: &str =
    "seq,id,from_addr,to_addr,type,created_at,ticket,reply_to,payload,acked_at";

pub fn msg_from_row(r: &Row) -> rusqlite::Result<Msg> {
    Ok(Msg {
        seq: r.get(0)?,
        id: r.get(1)?,
        from: r.get(2)?,
        to: r.get(3)?,
        typ: r.get(4)?,
        created_at: r.get(5)?,
        ticket: r.get(6)?,
        reply_to: r.get(7)?,
        payload: r.get(8)?,
        acked: r.get::<_, Option<i64>>(9)?.is_some(),
        acked_at: r.get(9)?,
    })
}

pub fn get_msg(c: &Connection, id: &str) -> rusqlite::Result<Option<Msg>> {
    c.query_row(
        &format!("SELECT {MSG_COLS} FROM messages WHERE id=?1"),
        [id],
        msg_from_row,
    )
    .optional()
}

/// The encrypted part of a message, or `None` when it cannot be opened (wrong master key or a damaged row).
fn try_open(key: &Key, m: &Msg) -> Option<(Value, Map<String, Value>)> {
    let v: Value =
        crypto::open(key, &m.id, &m.payload).and_then(|b| serde_json::from_slice(&b).ok())?;
    Some((
        v["body"].clone(),
        v["extra"].as_object().cloned().unwrap_or_default(),
    ))
}

/// The encrypted part of a message: `{body, extra}` (extra = unknown top-level fields, kept).
/// For the relay's own checks; one that cannot be opened is logged and read as empty. What a receiver gets is
/// `deliverable_json`, which holds such a message back.
pub fn open_payload(key: &Key, m: &Msg) -> (Value, Map<String, Value>) {
    try_open(key, m).unwrap_or_else(|| {
        tracing::error!(
            "message {} cannot be opened (wrong master key or damaged row); read as empty",
            m.id
        );
        (json!({}), Map::new())
    })
}

pub fn msg_json(key: &Key, m: &Msg) -> Value {
    let (body, extra) = open_payload(key, m);
    msg_json_of(m, body, extra)
}

/// The message as a receiver gets it, or `None` when the relay cannot open it (ORCH-3731, owner's pick): it is held
/// back from every inbox, list and feed, so no receiver acks it empty, and the relay log names it so the admin can
/// fix the key. It stays stored and unacked: the inbox hands it out once it opens again; lists and feeds that a
/// reader already paged past show it on a fresh read only.
pub fn deliverable_json(key: &Key, m: &Msg) -> Option<Value> {
    match try_open(key, m) {
        Some((body, extra)) => Some(msg_json_of(m, body, extra)),
        None => {
            held_back(m);
            None
        }
    }
}

/// The encrypted part of a message a receiver may be handed, or `None` when it is held back (see `deliverable_json`).
pub fn open_deliverable(key: &Key, m: &Msg) -> Option<(Value, Map<String, Value>)> {
    let v = try_open(key, m);
    if v.is_none() {
        held_back(m);
    }
    v
}

/// Logs a held-back message once per id while the relay runs (inbox long-polls and feeds read it again and again).
fn held_back(m: &Msg) {
    static LOGGED: std::sync::Mutex<Option<std::collections::HashSet<String>>> =
        std::sync::Mutex::new(None);
    {
        let mut seen = LOGGED.lock().unwrap_or_else(|e| e.into_inner());
        let seen = seen.get_or_insert_with(Default::default);
        if seen.len() >= 10_000 {
            seen.clear();
        }
        if !seen.insert(m.id.clone()) {
            return;
        }
    }
    tracing::error!(
        "message {} from {} to {} cannot be opened (wrong master key or damaged row); held back, not delivered",
        m.id,
        m.from,
        m.to
    );
}

fn msg_json_of(m: &Msg, body: Value, extra: Map<String, Value>) -> Value {
    // a v2 message (message-standard.md) is handed out as its envelope
    if m.typ.starts_with("m2:") {
        if let Some(v) = extra.get("msg2") {
            return v.clone();
        }
    }
    let mut o = extra;
    o.insert("schema".into(), "orch.msg/1".into());
    o.insert("id".into(), m.id.clone().into());
    o.insert("from".into(), m.from.clone().into());
    o.insert("to".into(), m.to.clone().into());
    o.insert("type".into(), m.typ.clone().into());
    o.insert("created_at".into(), m.created_at.clone().into());
    if let Some(t) = &m.ticket {
        o.insert("ticket".into(), t.clone().into());
    }
    if let Some(t) = &m.reply_to {
        o.insert("reply_to".into(), t.clone().into());
    }
    o.insert("body".into(), body);
    Value::Object(o)
}

const KNOWN: [&str; 9] = [
    "schema",
    "id",
    "from",
    "to",
    "type",
    "created_at",
    "ticket",
    "reply_to",
    "body",
];

/// Store a full message (already validated). `digest` identifies the submitted content for duplicate checks.
/// One savepoint (safe inside a caller's transaction): the message row and the rows kept next to it (blob links,
/// the taken-back marker) are all stored or none is.
pub fn insert_message(
    c: &Connection,
    key: &Key,
    msg: &Value,
    digest: &str,
) -> rusqlite::Result<()> {
    let nested = !c.is_autocommit(); // inside a caller's transaction: never end it here
    c.execute_batch("SAVEPOINT insert_message")?;
    match insert_message_rows(c, key, msg, digest) {
        Ok(()) => {
            // When this savepoint is the outermost one, RELEASE is the commit: if it fails without SQLite rolling
            // back, end the transaction so the next write does not silently nest inside it.
            let done = c.execute_batch("RELEASE insert_message");
            if done.is_err() && !nested && !c.is_autocommit() {
                let _ = c.execute_batch("ROLLBACK");
            }
            done
        }
        Err(e) => {
            // ROLLBACK TO and RELEASE run one by one: when either fails and this savepoint opened the transaction,
            // end it, so the shared connection never stays inside an open transaction holding the write lock.
            let undone = c.execute_batch("ROLLBACK TO insert_message").is_ok()
                && c.execute_batch("RELEASE insert_message").is_ok();
            if !undone && !nested && !c.is_autocommit() {
                let _ = c.execute_batch("ROLLBACK");
            }
            Err(e)
        }
    }
}

fn insert_message_rows(
    c: &Connection,
    key: &Key,
    msg: &Value,
    digest: &str,
) -> rusqlite::Result<()> {
    let s = |k: &str| msg[k].as_str().map(str::to_string);
    let id = s("id").unwrap_or_default();
    let extra: Map<String, Value> = msg
        .as_object()
        .map(|o| {
            o.iter()
                .filter(|(k, _)| !KNOWN.contains(&k.as_str()))
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect()
        })
        .unwrap_or_default();
    let payload = crypto::seal(
        key,
        &id,
        &serde_json::to_vec(&json!({"body": msg["body"], "extra": extra})).unwrap(),
    );
    let blob_id = if msg["type"] == "file" {
        msg["body"]["blob_id"].as_str().map(str::to_string)
    } else {
        None
    };
    // Blobs a text's ticket_view names: phones that got the text may read them (GET /v1/phone/blobs/<id>).
    if msg["type"] == "text" {
        for a in msg["body"]["ticket_view"]["attachments"]
            .as_array()
            .into_iter()
            .flatten()
        {
            if let Some(b) = a["blob_id"].as_str() {
                c.execute(
                    "INSERT OR IGNORE INTO view_blobs(blob_id,msg_id) VALUES(?1,?2)",
                    params![b, id],
                )?;
            }
        }
    }
    // ORCH-4005: thumbs an inbox_view names: the phone it went to may read them.
    if msg["type"] == "text" {
        for (b, _) in crate::rules::inbox_view_thumbs(&msg["body"]["inbox_view"]) {
            c.execute(
                "INSERT OR IGNORE INTO view_blobs(blob_id,msg_id) VALUES(?1,?2)",
                params![b, id],
            )?;
        }
    }
    // Blobs a question's card_files name: phones the question went to may read them too.
    if msg["type"] == "question" {
        for f in msg["body"]["card_files"].as_array().into_iter().flatten() {
            if let Some(b) = f["blob_id"].as_str() {
                c.execute(
                    "INSERT OR IGNORE INTO view_blobs(blob_id,msg_id) VALUES(?1,?2)",
                    params![b, id],
                )?;
            }
        }
    }
    // ORCH-3726: relay files a v2 message carries (`attachments[].id` = `b_…`): whoever the message reaches may read
    // them (GET /v1/blobs, /v1/phone/blobs), and a phone's upload stays as long as the message names it.
    if msg["type"].as_str().is_some_and(|t| t.starts_with("m2:")) {
        for a in msg["msg2"]["attachments"].as_array().into_iter().flatten() {
            if let Some(b) = a["id"].as_str().filter(|b| b.starts_with("b_")) {
                c.execute(
                    "INSERT OR IGNORE INTO view_blobs(blob_id,msg_id) VALUES(?1,?2)",
                    params![b, id],
                )?;
            }
        }
        // ORCH-5924: the files a ticket's page names, for the person's own devices only (as for a v1 text above): the
        // page is the ticket's state, or rides in the body of a result.
        let m2 = &msg["msg2"];
        if m2["to"] == "person" {
            for a in [&m2["state"], &m2["body"]]
                .into_iter()
                .filter_map(|p| p["ticket_view"]["attachments"].as_array())
                .flatten()
            {
                if let Some(b) = a["blob_id"].as_str() {
                    c.execute(
                        "INSERT OR IGNORE INTO view_blobs(blob_id,msg_id) VALUES(?1,?2)",
                        params![b, id],
                    )?;
                }
            }
        }
    }
    c.execute(
        "INSERT INTO messages(id,from_addr,to_addr,type,created_at,ticket,reply_to,blob_id,digest,payload,stored_at)
         VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11)",
        params![
            id,
            s("from"),
            s("to"),
            s("type"),
            s("created_at"),
            s("ticket"),
            s("reply_to"),
            blob_id,
            digest,
            payload,
            now()
        ],
    )?;
    // Written after the message row, so a failed message insert leaves no marker. The workspace took this question back (relay-api.md "Question taken back"): kept next to the question, so the
    // phone answer check and the open-question list see it without opening any payload.
    if msg["type"] == "text" && msg["body"].get("taken_back").is_some() {
        if let Some(q) = msg["reply_to"].as_str() {
            c.execute(
                "INSERT OR IGNORE INTO question_taken_back(question_id,msg_id) VALUES(?1,?2)",
                params![q, id],
            )?;
        }
    }
    Ok(())
}

/// The reason a question was taken back (None = it was not): read from the stored take-back text.
/// A database error is returned, never read as "not taken back" (callers answer 500).
pub fn taken_back_reason(c: &Connection, key: &Key, qid: &str) -> rusqlite::Result<Option<String>> {
    let Some(mid): Option<String> = c
        .query_row(
            "SELECT msg_id FROM question_taken_back WHERE question_id=?1",
            [qid],
            |r| r.get(0),
        )
        .optional()?
    else {
        return Ok(None);
    };
    // The marker row decides; an unreadable text only loses the reason (still taken back).
    let reason = get_msg(c, &mid)
        .ok()
        .flatten()
        .map(|m| {
            open_payload(key, &m).0["taken_back"]["reason"]
                .as_str()
                .unwrap_or("")
                .to_string()
        })
        .unwrap_or_default();
    Ok(Some(reason))
}

#[allow(clippy::too_many_arguments)]
/// A message made by the relay itself (answer, phone text, webhook, refresh-hint).
pub fn system_message(
    c: &Connection,
    key: &Key,
    from: &str,
    to: &str,
    typ: &str,
    ticket: Option<&str>,
    reply_to: Option<&str>,
    body: Value,
) -> rusqlite::Result<Value> {
    system_message_with_key(None, c, key, from, to, typ, ticket, reply_to, body)
}

#[allow(clippy::too_many_arguments)]
/// Same, with the ticket's display key (`key`, e.g. DM1-12) next to `ticket`.
pub fn system_message_with_key(
    ticket_key: Option<&str>,
    c: &Connection,
    key: &Key,
    from: &str,
    to: &str,
    typ: &str,
    ticket: Option<&str>,
    reply_to: Option<&str>,
    body: Value,
) -> rusqlite::Result<Value> {
    let mut m = json!({"schema": "orch.msg/1", "id": rand_id("m_", 16), "from": from, "to": to,
        "type": typ, "created_at": fmt_time(now()), "body": body});
    if let Some(t) = ticket {
        m["ticket"] = t.into();
        if let Some(k) = ticket_key {
            m["key"] = k.into();
        }
    }
    if let Some(t) = reply_to {
        m["reply_to"] = t.into();
    }
    insert_message(c, key, &m, "")?;
    Ok(m)
}

// ---------- workspaces ----------

pub fn online(last_seen: Option<i64>) -> bool {
    last_seen.is_some_and(|t| now() - t < ONLINE_SECS)
}

pub fn ws_name(c: &Connection, id: &str) -> Option<String> {
    c.query_row("SELECT name FROM workspaces WHERE id=?1", [id], |r| {
        r.get(0)
    })
    .ok()
}

pub fn phone_exists(c: &Connection, id: &str) -> bool {
    c.query_row("SELECT 1 FROM phones WHERE id=?1", [id], |_| Ok(()))
        .optional()
        .ok()
        .flatten()
        .is_some()
}

pub fn ws_exists(c: &Connection, id: &str) -> bool {
    ws_name(c, id).is_some()
}

/// A phone's workspace list without repeats (first one wins), also for rows saved before the admin API deduped.
pub fn parse_ws_list(s: &str) -> Vec<String> {
    let mut l = parse_list(s);
    let mut seen = std::collections::HashSet::new();
    l.retain(|w| seen.insert(w.clone()));
    l
}

/// The workspace list of a phone row, parsed with `parse_ws_list` exactly as `auth::phone` parses it
/// (send decisions use auth's own list; this is for the display `can` only).
pub fn phone_list(c: &Connection, phone_id: &str) -> Vec<String> {
    c.query_row(
        "SELECT workspaces FROM phones WHERE id=?1",
        [phone_id],
        |r| r.get::<_, String>(0),
    )
    .ok()
    .map(|l| parse_ws_list(&l))
    .unwrap_or_default()
}

/// The one send rule: `ws` is on the phone's list (`list` = what `auth::phone` returned) and exists.
/// /v1/phone/send decides with this (a bool, never JSON); the display `can` is built from it.
pub fn phone_may_send(c: &Connection, list: &[String], ws: &str) -> bool {
    list.iter().any(|w| w == ws) && ws_exists(c, ws) && !crate::idle::unlinked(c, ws)
}

/// Display only (a UI hint, never authorization): `files` is NOT a file permission, uploads are checked in send.
/// Tasks reach a workspace as a chat text its helper may turn into a ticket, so tasks follows chat.
pub fn phone_can(c: &Connection, phone_id: &str, ws: &str) -> Value {
    let allowed = phone_may_send(c, &phone_list(c, phone_id), ws);
    json!({"chat": allowed, "tasks": allowed, "files": allowed})
}

pub fn parse_list(s: &str) -> Vec<String> {
    serde_json::from_str(s).unwrap_or_default()
}

/// `{id,name,description,tags,online,last_seen}` for one workspace.
pub fn ws_card(r: &Row) -> rusqlite::Result<Value> {
    let last: Option<i64> = r.get(4)?;
    Ok(
        json!({"id": r.get::<_, String>(0)?, "name": r.get::<_, String>(1)?,
        "description": r.get::<_, String>(2)?, "tags": parse_list(&r.get::<_, String>(3)?),
        "online": online(last), "last_seen": last.map(fmt_time),
        "description_by": r.get::<_, String>(5)?, "tags_by": r.get::<_, String>(6)?}),
    )
}

/// ORCH-3183: remember whether a workspace's last item for the person's phones took the old path (`old`: a v1
/// message to `phones` or one phone; its phones then miss the feed's chats and ticket pages) or the one feed. The
/// admin page and the phone name such a workspace as needing an update. Never fails the send.
pub fn note_phone_path(c: &Connection, ws: &str, old: bool) {
    let _ = if old {
        c.execute(
            "UPDATE workspaces SET phone_old_path_at=COALESCE(phone_old_path_at, ?2) WHERE id=?1",
            rusqlite::params![ws, crate::util::now()],
        )
    } else {
        c.execute(
            "UPDATE workspaces SET phone_old_path_at=NULL WHERE id=?1 AND phone_old_path_at IS NOT NULL",
            [ws],
        )
    };
}

/// The workspace still sends the person's phones on the old path (see `note_phone_path`).
pub fn phone_outdated(c: &Connection, ws: &str) -> bool {
    c.query_row(
        "SELECT phone_old_path_at IS NOT NULL FROM workspaces WHERE id=?1",
        [ws],
        |r| r.get::<_, bool>(0),
    )
    .unwrap_or(false)
}

/// What a workspace may say it answers when a phone asks (`PATCH /v1/me {phone_asks}`, ORCH-5923).
pub const PHONE_ASKS: [&str; 1] = ["find"];

/// What this workspace said it answers when a phone asks; `[]` = it never said (an older orch).
pub fn phone_asks(c: &Connection, ws: &str) -> Vec<String> {
    c.query_row("SELECT phone_asks FROM workspaces WHERE id=?1", [ws], |r| {
        r.get::<_, Option<String>>(0)
    })
    .ok()
    .flatten()
    .map(|s| parse_list(&s))
    .unwrap_or_default()
}

pub fn answers(c: &Connection, ws: &str, ask: &str) -> bool {
    phone_asks(c, ws).iter().any(|a| a == ask)
}

pub const WS_CARD_COLS: &str = "id,name,description,tags,last_seen,description_by,tags_by";

/// The change a workspace proposed for its own profile, or `null`. Only the proposed fields are set.
pub fn pending(c: &Connection, id: &str) -> Value {
    c.query_row(
        "SELECT pending_description,pending_tags,pending_at,pending_rev FROM workspaces WHERE id=?1",
        [id],
        |r| {
            let (d, t, at, rev): (Option<String>, Option<String>, Option<i64>, Option<String>) =
                (r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?);
            Ok(match at {
                Some(at) => {
                    json!({"description": d, "tags": t.map(|t| parse_list(&t)), "at": fmt_time(at), "rev": rev})
                }
                None => Value::Null,
            })
        },
    )
    .unwrap_or(Value::Null)
}

/// Allowed in a description: letters, marks, numbers, punctuation, symbols and ordinary spaces
/// (Unicode categories L, M, N, P, S, Zs). Control, format (bidi, zero-width), line and paragraph separators are not.
fn good_char(c: char) -> bool {
    use unicode_general_category::GeneralCategory as G;
    !matches!(
        unicode_general_category::get_general_category(c),
        G::Control
            | G::Format
            | G::Surrogate
            | G::PrivateUse
            | G::Unassigned
            | G::LineSeparator
            | G::ParagraphSeparator
    ) && !default_ignorable(c)
}

/// Default_Ignorable_Code_Point (invisible: variation selectors, fillers, ...) plus the braille blank.
fn default_ignorable(c: char) -> bool {
    matches!(c as u32,
        0x00AD | 0x034F | 0x061C | 0x115F..=0x1160 | 0x17B4..=0x17B5 | 0x180B..=0x180F
        | 0x200B..=0x200F | 0x202A..=0x202E | 0x2060..=0x206F | 0x2800 | 0x3164
        | 0xFE00..=0xFE0F | 0xFEFF | 0xFFA0 | 0xFFF0..=0xFFF8 | 0x1BCA0..=0x1BCA3
        | 0x1D173..=0x1D17A | 0xE0000..=0xE0FFF)
}

/// More than 2 combining marks in a row on one base character ("zalgo").
fn too_many_marks(d: &str) -> bool {
    use unicode_general_category::GeneralCategory as G;
    let mut run = 0;
    for c in d.chars() {
        if matches!(
            unicode_general_category::get_general_category(c),
            G::NonspacingMark | G::SpacingMark | G::EnclosingMark
        ) {
            run += 1;
            if run > 2 {
                return true;
            }
        } else {
            run = 0;
        }
    }
    false
}

/// Description of a workspace (admin- or self-written): plain one-line text (NFC-normalised), up to 280 characters.
/// A workspace name the admin types (ORCH-3731): 1 to 80 characters of plain text on one line, the same characters
/// as a description; returned trimmed.
pub fn valid_ws_name(n: &str) -> Result<String, &'static str> {
    let n = n.trim();
    if n.is_empty() || n.chars().count() > 80 {
        return Err("Give the workspace a name (up to 80 characters).");
    }
    if !n.chars().all(good_char) {
        return Err("The name must be plain text on one line (letters, numbers, punctuation and symbols only).");
    }
    Ok(n.to_string())
}

pub fn valid_description(d: &str) -> Result<String, &'static str> {
    use unicode_normalization::UnicodeNormalization;
    let d: String = d.trim().nfc().collect();
    if d.chars().count() > 280 {
        return Err("The description can be up to 280 characters.");
    }
    if !d.chars().all(good_char) {
        return Err("The description must be plain text on one line (letters, numbers, punctuation and symbols only).");
    }
    if too_many_marks(&d) {
        return Err("The description has too many stacked accents or marks.");
    }
    Ok(d)
}

/// Display name a phone gives at pairing: NFC, trimmed, characters outside the description allowlist dropped,
/// at most 60 characters. `None` when nothing is left (the admin's label stays).
pub fn clean_phone_name(n: &str) -> Option<String> {
    use unicode_normalization::UnicodeNormalization;
    let n: String = n.nfc().filter(|c| good_char(*c)).collect();
    let n: String = n.trim().chars().take(60).collect();
    let n = n.trim().to_string();
    (!n.is_empty()).then_some(n)
}

/// Tag: lowercase letters, digits and hyphens, 1 to 24 characters.
pub fn valid_tag(t: &str) -> bool {
    (1..=24).contains(&t.len())
        && t.bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

pub fn valid_tags(a: &[Value]) -> Result<Vec<String>, &'static str> {
    if a.len() > 8 {
        return Err("Use at most 8 tags.");
    }
    a.iter()
        .map(|t| match t.as_str() {
            Some(t) if valid_tag(t.trim()) => Ok(t.trim().to_string()),
            _ => Err("Each tag is 1 to 24 characters: lowercase letters, digits and hyphens."),
        })
        .collect()
}

/// What `from` may send to `to`: its pair rule, plus messages and files when both are in one group that lets its
/// members message each other. `None` = no rule and no such group.
pub fn rule_flags(c: &Connection, from: &str, to: &str) -> Option<[bool; 4]> {
    let rule = c
        .query_row(
            "SELECT text,files,delegate,start FROM rules WHERE from_id=?1 AND to_id=?2",
            [from, to],
            |r| Ok([r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?]),
        )
        .optional()
        .ok()
        .flatten();
    if crate::groups::may_talk(c, from, to) {
        let mut f = rule.unwrap_or([false; 4]);
        f[0] = true;
        f[1] = true;
        return Some(f);
    }
    rule
}

/// ORCH-2846: `a` and `b` may send each other texts (pair rules or a talk group, both ways) and neither is unlinked:
/// the admin already lets them chat, so either can be added to a chat the other hosts.
pub fn talk_both_ways(c: &Connection, a: &str, b: &str) -> bool {
    a != b
        && rule_flags(c, a, b).is_some_and(|f| f[0])
        && rule_flags(c, b, a).is_some_and(|f| f[0])
        && !crate::idle::unlinked(c, a)
        && !crate::idle::unlinked(c, b)
}

fn can(f: Option<[bool; 4]>) -> Value {
    let f = f.unwrap_or([false; 4]);
    json!({"text": f[0], "files": f[1], "delegate": f[2], "start": f[3]})
}

/// workspaces.schema.json: every workspace with a pair rule to or from `me`.
pub fn directory(c: &Connection, key: &Key, me: &str) -> rusqlite::Result<Value> {
    let mut st = c.prepare(&format!(
        "SELECT {} FROM workspaces WHERE id!=?1 AND unlinked_at IS NULL AND (
           id IN (SELECT to_id FROM rules WHERE from_id=?1) OR id IN (SELECT from_id FROM rules WHERE to_id=?1)
           OR id IN ({}))
         ORDER BY name",
        WS_CARD_COLS,
        crate::groups::TALK_PEERS_SQL
    ))?;
    let cards: Vec<Value> = st.query_map([me], ws_card)?.collect::<Result<_, _>>()?;
    let items: Vec<Value> = cards
        .into_iter()
        .map(|mut w| {
            let id = w["id"].as_str().unwrap().to_string();
            w["can_send"] = can(rule_flags(c, me, &id));
            w["accepts_from"] = can(rule_flags(c, &id, me));
            w["signing_key"] = crate::signkeys::info(c, &id);
            w["signing_key_state"] = crate::signgate::state_info(c, &id);
            w["msg"] = crate::msgv2::caps_or_v1(c, &id);
            // ORCH-4229: the Relay page shows each peer with its own icon and colour (allowlisted values only)
            crate::look::add_to(c, &mut w, false);
            crate::idle::add_to(c, &mut w);
            w
        })
        .collect();
    // ORCH-3386: partners' workspaces linked to this one ("Acme AG · Procurement")
    let mut items = items;
    items.extend(crate::fedlinks::directory(c, key, me)?);
    Ok(
        json!({"schema": "orch.workspaces/1", "self": me, "updated_at": fmt_time(now()), "workspaces": items,
            "phones": phones_of(c, me)?}),
    )
}

/// Paired devices (signed in) whose list holds workspace `ws`: `[{id, name, kind, online, last_seen}]` by name;
/// `kind` is `phone` or `browser`.
/// The admin's phone pairing is the rule: these phones may reach `ws` and `ws` may send text/questions to them.
pub fn phones_of(c: &Connection, ws: &str) -> rusqlite::Result<Vec<Value>> {
    let mut st = c.prepare(
        "SELECT id,name,workspaces,last_seen,kind FROM phones WHERE token_hash IS NOT NULL ORDER BY name, id",
    )?;
    let rows = st.query_map([], |r| {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, String>(2)?,
            r.get::<_, Option<i64>>(3)?,
            r.get::<_, String>(4)?,
        ))
    })?;
    let mut out = vec![];
    for row in rows {
        let (id, name, list, last, kind) = row?;
        if parse_list(&list).iter().any(|w| w == ws) {
            let kind = crate::webapp::outward_kind(&kind);
            let mut p = json!({"id": id, "name": name, "kind": kind, "online": online(last), "last_seen": last.map(fmt_time)});
            p["msg"] = crate::msgv2::caps_or_v1(c, &id);
            if let Some(person) = person_of_phone(c, &id, ws)? {
                p["person"] = person;
            }
            crate::phonekeys::add_to_card(c, &mut p);
            crate::idle::add_to(c, &mut p);
            out.push(p);
        }
    }
    Ok(out)
}

/// The relay person a phone belongs to (ORCH-6954): `{id, name, right}`, `right` = `owner` | `member` on
/// workspace `ws`, null when the person has none there. None for a device without a person.
fn person_of_phone(c: &Connection, pid: &str, ws: &str) -> rusqlite::Result<Option<Value>> {
    c.query_row(
        "SELECT p.id, p.name, (SELECT access FROM person_rights r WHERE r.person=p.id AND r.workspace=?2)
         FROM phones d JOIN people p ON p.id=d.person_id WHERE d.id=?1",
        params![pid, ws],
        |r| {
            Ok(json!({"id": r.get::<_, String>(0)?, "name": r.get::<_, String>(1)?,
                "right": r.get::<_, Option<String>>(2)?}))
        },
    )
    .optional()
}

/// True when phone `pid` is paired (signed in) and may reach workspace `ws`. ORCH-3730: one lookup of this phone,
/// not a card of every phone.
pub fn phone_reaches(c: &Connection, pid: &str, ws: &str) -> bool {
    c.query_row(
        "SELECT EXISTS(SELECT 1 FROM phones p, json_each(CASE WHEN json_valid(p.workspaces) THEN p.workspaces ELSE '[]' END) j
         WHERE p.id=?1 AND p.token_hash IS NOT NULL AND j.value=?2)",
        params![pid, ws],
        |r| r.get(0),
    )
    .unwrap_or(false)
}

/// The workspaces in a phone's list (empty when there is no such phone).
pub fn phone_workspaces(c: &Connection, pid: &str) -> Vec<String> {
    c.query_row("SELECT workspaces FROM phones WHERE id=?1", [pid], |r| {
        r.get::<_, String>(0)
    })
    .optional()
    .ok()
    .flatten()
    .map(|l| parse_list(&l))
    .unwrap_or_default()
}

/// `me` plus every workspace connected to it by a pair rule or a group that lets its members message each other.
pub fn related(c: &Connection, me: &str) -> Vec<String> {
    let mut v = vec![me.to_string()];
    if let Ok(mut st) = c.prepare(
        "SELECT to_id FROM rules WHERE from_id=?1 UNION SELECT from_id FROM rules WHERE to_id=?1",
    ) {
        if let Ok(rows) = st.query_map([me], |r| r.get::<_, String>(0)) {
            v.extend(rows.flatten());
        }
    }
    v.extend(crate::groups::talk_peers(c, me));
    v
}

/// Raise `version` by 1 and send one refresh-hint to each existing workspace in `ws` (replacing an unread one).
/// None for an unlinked workspace (ORCH-2798: nothing is stored for it; linking it again starts with a refresh).
pub fn bump_and_hint(c: &Connection, key: &Key, ws: &[String]) -> rusqlite::Result<i64> {
    let v = bump_version(c)?;
    let mut seen = std::collections::HashSet::new();
    for w in ws {
        if !seen.insert(w.clone()) || !ws_exists(c, w) || crate::idle::unlinked(c, w) {
            continue;
        }
        c.execute(
            "DELETE FROM messages WHERE to_addr=?1 AND type='refresh-hint' AND acked_at IS NULL",
            [w],
        )?;
        system_message(
            c,
            key,
            "admin",
            w,
            "refresh-hint",
            None,
            None,
            json!({"version": v}),
        )?;
    }
    Ok(v)
}

/// Messages one `purge_batch` deletes (ORCH-3730: the purge gives the lock back between batches).
pub const PURGE_BATCH: usize = 500;

/// A message one workspace sent another: (id, from, to, type, ticket).
type Lost = (String, String, String, String, Option<String>);

/// ORCH-4802: what the purge is about to drop unread. The same rows as the delete that follows (`limit` -1 = all).
fn not_picked_up(c: &Connection, cutoff: i64, limit: i64) -> rusqlite::Result<Vec<Lost>> {
    c.prepare(
        "SELECT id,from_addr,to_addr,type,ticket FROM messages
         WHERE seq IN (SELECT seq FROM messages WHERE stored_at<?1 ORDER BY seq LIMIT ?2)
           AND acked_at IS NULL AND from_addr GLOB 'ws_*' AND to_addr GLOB 'ws_*'",
    )?
    .query_map(params![cutoff, limit], |r| {
        Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
    })?
    .collect()
}

/// R3.1 (failed is visible): each sender gets one `control` note per receiver that never confirmed, naming
/// the messages, so none keeps reading as sent. After the delete, so the note is never among the rows that go.
fn tell_not_picked_up(c: &Connection, key: &Key, lost: Vec<Lost>) -> rusqlite::Result<()> {
    let mut pairs: std::collections::BTreeMap<(String, String), Vec<Lost>> = Default::default();
    for row in lost {
        pairs
            .entry((row.1.clone(), row.2.clone()))
            .or_default()
            .push(row);
    }
    for ((from, to), rows) in pairs {
        if !ws_exists(c, &from) {
            continue;
        }
        let ids: Vec<&str> = rows.iter().map(|r| r.0.as_str()).collect();
        let (id, _, _, typ, ticket) = &rows[0];
        // the note carries a ticket only when all of them were about that one
        let ticket = ticket
            .as_deref()
            .filter(|t| rows.iter().all(|r| r.4.as_deref() == Some(*t)));
        system_message(
            c,
            key,
            "admin",
            &from,
            "control",
            ticket,
            Some(id),
            json!({"control": "not_delivered", "to": to, "type": typ, "ids": ids}),
        )?;
    }
    Ok(())
}

/// Delete at most `PURGE_BATCH` messages older than 90 days (the oldest first); returns how many went.
pub fn purge_batch(c: &Connection, key: &Key, at: i64) -> rusqlite::Result<usize> {
    let tx = c.unchecked_transaction()?;
    let cutoff = at - RETENTION_SECS;
    let lost = not_picked_up(&tx, cutoff, PURGE_BATCH as i64)?;
    let n = tx.execute(
        "DELETE FROM messages WHERE seq IN (SELECT seq FROM messages WHERE stored_at<?1 ORDER BY seq LIMIT ?2)",
        params![cutoff, PURGE_BATCH as i64],
    )?;
    tell_not_picked_up(&tx, key, lost)?;
    tx.commit()?;
    Ok(n)
}

/// Delete messages and blobs older than 90 days, in one go on one connection (tests, tools).
pub fn purge(
    c: &Connection,
    key: &Key,
    data_dir: &Path,
    at: i64,
) -> rusqlite::Result<(usize, usize)> {
    purge_each(|piece| piece(c), key, data_dir, at)
}

/// The purge as a row of small pieces (ORCH-5031). `hold` runs one piece on the connection and returns its
/// count; the running relay takes the database lock for each piece on its own and gives it back in between, so
/// no request waits for the whole purge. Old messages and old files go `PURGE_BATCH` at a time, and a file is
/// deleted from the disk after its piece, outside the lock. Returns (messages, files) deleted.
pub fn purge_each(
    mut hold: impl FnMut(&dyn Fn(&Connection) -> rusqlite::Result<usize>) -> rusqlite::Result<usize>,
    key: &Key,
    data_dir: &Path,
    at: i64,
) -> rusqlite::Result<(usize, usize)> {
    let cutoff = at - RETENTION_SECS;
    let mut m = 0;
    loop {
        let n = hold(&|c| purge_batch(c, key, at))?;
        m += n;
        if n < PURGE_BATCH {
            break;
        }
    }
    for t in [
        "view_blobs",
        "phone_blobs",
        "webhook_blobs",
        "phone_client_ids",
    ] {
        hold(&|c| {
            c.execute(
                &format!("DELETE FROM {t} WHERE msg_id NOT IN (SELECT id FROM messages)"),
                [],
            )
        })?;
    }
    // ORCH-5466: an Inbox file the workspace acked and fetched a day ago goes before its message does
    hold(&|c| {
        c.execute(
            "DELETE FROM webhook_blobs WHERE fetched_at<?1
             AND msg_id IN (SELECT id FROM messages WHERE acked_at IS NOT NULL)",
            [at - crate::webhooks::FETCHED_KEEP_SECS],
        )
    })?;
    // the mark "taken back" goes with its question
    hold(&|c| {
        c.execute(
            "DELETE FROM question_taken_back WHERE question_id NOT IN (SELECT id FROM messages)",
            [],
        )
    })?;
    // ORCH-4940: no message to or from a device that ended this long ago is left
    hold(&|c| c.execute("DELETE FROM person_devices WHERE ended_at<?1", [cutoff]))?;
    hold(&|c| {
        // replay marks of verified webhooks: as long as messages, and none for a removed webhook
        c.execute(
            "DELETE FROM webhook_seen WHERE at<?1 OR webhook NOT IN (SELECT id FROM webhooks)",
            [cutoff],
        )?;
        c.execute("DELETE FROM phone_mutes WHERE until>=0 AND until<?1", [at])?;
        c.execute(
            "DELETE FROM phone_mute_all WHERE until>=0 AND until<?1",
            [at],
        )?;
        c.execute(
            "DELETE FROM phone_group_mutes WHERE until>=0 AND until<?1",
            [at],
        )?;
        for t in ["phone_mutes", "phone_mute_all", "phone_group_mutes"] {
            c.execute(
                &format!("DELETE FROM {t} WHERE phone NOT IN (SELECT id FROM phones)"),
                [],
            )?;
        }
        // the settings of a removed device stay only while its read-aloud use counts for its person: this month
        c.execute(
            "DELETE FROM phone_settings WHERE tts_month<>?1 AND phone NOT IN (SELECT id FROM phones)",
            [month_key(at)],
        )
    })?;
    // A blob a stored problem names goes with that problem (crate::problems::purge), not by its own age.
    hold(&|c| crate::problems::purge(c, data_dir, cutoff))?;
    let mut b = 0;
    loop {
        let ids = std::cell::RefCell::new(Vec::new());
        let n = hold(&|c| {
            *ids.borrow_mut() = purge_blob_batch(c, at)?;
            Ok(ids.borrow().len())
        })?;
        // ORCH-3729: the row went first, the file goes after; an error never leaves a row whose file is gone
        for id in ids.borrow().iter() {
            let _ = std::fs::remove_file(data_dir.join("blobs").join(id));
        }
        b += n;
        if n < PURGE_BATCH {
            break;
        }
    }
    hold(&|c| {
        c.execute("DELETE FROM gone_events WHERE at<?1", [cutoff])?;
        c.execute("DELETE FROM pair_codes WHERE expires_at<?1", [at - 86400])?;
        c.execute("DELETE FROM connect_codes WHERE expires_at<?1", [at])
    })?;
    Ok((m, b))
}

/// Delete the rows of at most `PURGE_BATCH` files that ran out and return their ids (the caller deletes the
/// files): older than 90 days, a phone upload never named in a sent text or v2 message after 24 hours, or an
/// Inbox file no webhook message holds any more (its row and its hold are stored together, so none is new).
/// ORCH-3731: an old upload that a newer stored message still names stays until that message goes.
fn purge_blob_batch(c: &Connection, at: i64) -> rusqlite::Result<Vec<String>> {
    let mut st = c.prepare(
        "DELETE FROM blobs WHERE id IN (
           SELECT id FROM blobs WHERE (created_at<?1 OR (uploader LIKE 'ph\\_%' ESCAPE '\\' AND created_at<?2
             AND id NOT IN (SELECT blob_id FROM phone_blobs) AND id NOT IN (SELECT blob_id FROM view_blobs))
             OR uploader LIKE 'webhook:%')
             AND id NOT IN (SELECT blob_id FROM problems)
             AND id NOT IN (SELECT blob_id FROM messages WHERE blob_id IS NOT NULL)
             AND id NOT IN (SELECT blob_id FROM view_blobs) AND id NOT IN (SELECT blob_id FROM phone_blobs)
             AND id NOT IN (SELECT blob_id FROM webhook_blobs)
           LIMIT ?3)
         RETURNING id",
    )?;
    let ids = st
        .query_map(
            params![at - RETENTION_SECS, at - 86400, PURGE_BATCH as i64],
            |r| r.get(0),
        )?
        .collect();
    ids
}

// ---------- phone v3: mute, settings ----------

/// Mute marker for "forever" in `phone_mutes.until`.
pub const MUTE_FOREVER: i64 = -1;

fn mute_value(u: Option<i64>) -> Value {
    match u {
        Some(MUTE_FOREVER) => "forever".into(),
        Some(t) if t > now() => fmt_time(t).into(),
        _ => Value::Null,
    }
}

/// `muted_until` of a workspace for a phone: `null`, a time, or `"forever"`.
pub fn muted_until(c: &Connection, pid: &str, ws: &str) -> Value {
    mute_value(
        c.query_row(
            "SELECT until FROM phone_mutes WHERE phone=?1 AND ws=?2",
            [pid, ws],
            |r| r.get(0),
        )
        .optional()
        .ok()
        .flatten(),
    )
}

/// `mute_all_until` of a phone: `null`, a time, or `"forever"`.
pub fn mute_all_until(c: &Connection, pid: &str) -> Value {
    mute_value(
        c.query_row(
            "SELECT until FROM phone_mute_all WHERE phone=?1",
            [pid],
            |r| r.get(0),
        )
        .optional()
        .ok()
        .flatten(),
    )
}

/// `muted_until` of one group (host, id) for a phone.
pub fn group_muted_until(c: &Connection, pid: &str, host: &str, grp: &str) -> Value {
    mute_value(
        c.query_row(
            "SELECT until FROM phone_group_mutes WHERE phone=?1 AND host=?2 AND grp=?3",
            [pid, host, grp],
            |r| r.get(0),
        )
        .optional()
        .ok()
        .flatten(),
    )
}

/// Delete mute all and every group mute of a phone (signout, phone removed).
pub fn forget_phone_mutes(c: &Connection, pid: &str) {
    for sql in [
        "DELETE FROM phone_mute_all WHERE phone=?1",
        "DELETE FROM phone_group_mutes WHERE phone=?1",
    ] {
        let _ = c.execute(sql, [pid]);
    }
}

/// Delete a phone's group mutes of host `ws` (the workspace left its list, or was deleted).
pub fn forget_group_mutes_of(c: &Connection, pid: &str, ws: &str) {
    let _ = c.execute(
        "DELETE FROM phone_group_mutes WHERE phone=?1 AND host=?2",
        [pid, ws],
    );
}

/// Active group mutes of a phone for hosts still on its list, `[{host, id, muted_until}]`.
pub fn group_mutes(c: &Connection, pid: &str) -> Vec<Value> {
    let on_list = phone_workspaces(c, pid);
    let Ok(mut st) =
        c.prepare("SELECT host,grp,until FROM phone_group_mutes WHERE phone=?1 ORDER BY host,grp")
    else {
        return vec![];
    };
    st.query_map([pid], |r| {
        Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get(2)?))
    })
    .map(|rows| {
        rows.flatten()
            .filter(|(h, ..)| on_list.contains(h))
            .filter_map(|(h, g, u)| {
                let m = mute_value(Some(u));
                (!m.is_null()).then(|| json!({"host": h, "id": g, "muted_until": m}))
            })
            .collect()
    })
    .unwrap_or_default()
}

/// Drop expired group mutes of a phone (keeps the table and the 100 cap honest).
pub fn purge_group_mutes(c: &Connection, pid: &str) {
    let _ = c.execute(
        "DELETE FROM phone_group_mutes WHERE phone=?1 AND until<>?2 AND until<=?3",
        params![pid, MUTE_FOREVER, now()],
    );
}

/// True when phone `pid` must get no push for anything: mute all, or the workspace `ws` muted
/// (forever, or until a time in the future).
pub fn is_muted(c: &Connection, pid: &str, ws: &str) -> bool {
    !mute_all_until(c, pid).is_null() || !muted_until(c, pid, ws).is_null()
}

/// The whole push decision for one phone and one message from workspace `ws` (relay-api.md "Muted").
pub fn push_muted(c: &Connection, pid: &str, ws: &str, body: &Value) -> bool {
    push_muted_at(c, pid, ws, body, now())
}

/// `push_muted` at instant `at` (the contract vector replays fixed clocks): a mute is active when it is
/// `"forever"` or ends after `at`.
pub fn push_muted_at(c: &Connection, pid: &str, ws: &str, body: &Value, at: i64) -> bool {
    let active = |sql: &str, args: &[&str]| -> bool {
        c.query_row(sql, rusqlite::params_from_iter(args), |r| {
            r.get::<_, i64>(0)
        })
        .optional()
        .ok()
        .flatten()
        .is_some_and(|u| u == MUTE_FOREVER || u > at)
    };
    if active("SELECT until FROM phone_mute_all WHERE phone=?1", &[pid])
        || active(
            "SELECT until FROM phone_mutes WHERE phone=?1 AND ws=?2",
            &[pid, ws],
        )
    {
        return true;
    }
    ["group", "group_ref"].iter().any(|k| {
        match (body[*k]["host"].as_str(), body[*k]["id"].as_str()) {
            (Some(h), Some(g)) => active(
                "SELECT until FROM phone_group_mutes WHERE phone=?1 AND host=?2 AND grp=?3",
                &[pid, h, g],
            ),
            _ => false,
        }
    })
}

/// Current calendar month (UTC) as `YYYY-MM`: the key of `phone_settings.tts_month`.
pub fn month_key(t: i64) -> String {
    fmt_time(t).chars().take(7).collect()
}

fn num(x: f64) -> Value {
    if x.fract() == 0.0 && x.abs() < 1e9 {
        Value::from(x as i64)
    } else {
        Value::from(x)
    }
}

/// Read-aloud use in `month` that counts against `pid`'s limit (ORCH-4143): the sum over every device of the same
/// person when `pid` belongs to one, else `pid`'s own. A device that was removed since (signed out of the web app,
/// removed by the admin or for silence) still counts: its use is kept with the person (`phone_settings.person`).
pub fn tts_used_counted(c: &Connection, pid: &str, month: &str) -> f64 {
    c.query_row(
        "SELECT COALESCE(SUM(s.tts_used_usd), 0) FROM phone_settings s
         WHERE s.tts_month=?2 AND (s.phone=?1 OR EXISTS (
           SELECT 1 FROM phones me WHERE me.id=?1 AND me.person_id IS NOT NULL AND (
             s.person=me.person_id
             OR s.phone IN (SELECT o.id FROM phones o WHERE o.person_id=me.person_id))))",
        params![pid, month],
        |r| r.get(0),
    )
    .unwrap_or(0.0)
}

/// `{speak, swiss_german, tts_cap_usd, tts_used_usd_month}` of a phone (defaults when it never changed them).
/// `tts_used_usd` / `tts_month` are written by the speech route: usage counts only while `tts_month` is this month.
pub fn phone_settings(c: &Connection, pid: &str) -> Value {
    let row: Option<(String, bool, f64)> = c
        .query_row(
            "SELECT speak,swiss_german,tts_cap_usd FROM phone_settings WHERE phone=?1",
            [pid],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()
        .ok()
        .flatten();
    let (speak, swiss, cap) = row.unwrap_or(("auto".into(), false, 10.0));
    let used = tts_used_counted(c, pid, &month_key(now()));
    json!({"speak": speak, "swiss_german": swiss, "tts_cap_usd": num(cap), "tts_used_usd_month": num(used),
        "mute_all_until": mute_all_until(c, pid), "group_mutes": group_mutes(c, pid)})
}

#[cfg(test)]
mod add_column_tests {
    use super::*;
    use rusqlite::OpenFlags;

    #[test]
    fn adds_a_missing_column_once() {
        let c = Connection::open_in_memory().unwrap();
        c.execute_batch("CREATE TABLE t(a TEXT)").unwrap();
        assert!(add_column(&c, "t", "b INTEGER NOT NULL DEFAULT 7").unwrap());
        assert!(!add_column(&c, "t", "b INTEGER NOT NULL DEFAULT 7").unwrap());
        c.execute("INSERT INTO t(a) VALUES('x')", []).unwrap();
        let b: i64 = c.query_row("SELECT b FROM t", [], |r| r.get(0)).unwrap();
        assert_eq!(b, 7);
    }

    /// A database from an older version that cannot be written: the start fails and says so in one sentence,
    /// it never comes up without the column.
    #[test]
    fn a_database_that_cannot_be_written_fails_the_start_with_one_sentence() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("relay.db");
        {
            let c = Connection::open(&path).unwrap();
            crate::signin::register_fold(&c).unwrap();
            init(&c).unwrap();
            // as an older version left it; back to a rollback journal so the read-only open needs no side files
            c.execute_batch(
                "ALTER TABLE phones DROP COLUMN orch_version; PRAGMA journal_mode=DELETE;",
            )
            .unwrap();
        }
        let ro = Connection::open_with_flags(&path, OpenFlags::SQLITE_OPEN_READ_ONLY).unwrap();
        let e = add_column(&ro, "phones", "orch_version TEXT").unwrap_err();
        assert!(
            e.to_string()
                .contains("adding the column phones.orch_version"),
            "{e}"
        );
        crate::signin::register_fold(&ro).unwrap();
        let said = start_error(init(&ro).unwrap_err());
        assert!(
            said.starts_with("The database could not be prepared for this version ("),
            "{said}"
        );
        assert!(said.ends_with("then start again."), "{said}");
        assert_eq!(said.matches(". ").count(), 0, "one sentence: {said}");
    }

    /// Any other failure than "already there" is an error too (here: the table is not there).
    #[test]
    fn another_failure_is_not_swallowed() {
        let c = Connection::open_in_memory().unwrap();
        let e = add_column(&c, "nope", "b TEXT").unwrap_err();
        assert!(e.to_string().contains("adding the column nope.b"), "{e}");
    }
}
