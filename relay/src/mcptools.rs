//! The tools of a shared MCP server (ORCH-5191, contracts/mcp-shared.md 3.2 and 4.3; admin routes in relay-api.md).
//! The relay looks at the server's list, the admin ticks tools, and helpers only ever get the **ticked copy**: names,
//! descriptions and inputs as the admin saw them. A new server has none ticked. The relay looks again once a day and
//! shows what is new, changed or gone; nothing switches on, off or over by itself.
use crate::api::parse_body;
use crate::auth;
use crate::crypto::Key;
use crate::error::*;
use crate::mcpshared::{self as shared, After401, Why};
use crate::mcpwire::{self as wire, Peer};
use crate::state::AppState;
use crate::util::*;
use axum::body::Bytes;
use axum::extract::{Path, State};
use axum::http::HeaderMap;
use axum::Json;
use base64::Engine;
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::time::Duration;

/// One whole look, from the connection to the last page.
const LOOK: Duration = Duration::from_secs(60);
const LOOK_EVERY: i64 = 86_400;
/// After a daily look that did not get through.
const LOOK_AGAIN: i64 = 3600;
const PAGES_MAX: usize = 50;
const TOOLS_MAX: usize = 1000;
const LOOK_BYTES: usize = 2 * 1024 * 1024;
/// A helper reads the whole ticked copy at every start.
const TICKED_MAX: usize = 200;
const TICKED_BYTES: usize = 512 * 1024;
/// The biggest whole number MCP lets into a header.
const FAR: i64 = (1 << 53) - 1;

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS mcp_shared_tools(name TEXT NOT NULL, tool TEXT NOT NULL, copy BLOB NOT NULL,
            PRIMARY KEY(name, tool));
        CREATE TABLE IF NOT EXISTS mcp_shared_look(name TEXT PRIMARY KEY, newer INTEGER NOT NULL,
            at INTEGER NOT NULL, look BLOB NOT NULL);",
    )
}

/// What a helper gets of a tool, and nothing else.
#[derive(Clone, Serialize, Deserialize)]
pub struct Tool {
    pub name: String,
    pub description: String,
    #[serde(rename = "inputSchema")]
    pub schema: Value,
}

/// A tool as the server showed it last.
#[derive(Clone, Serialize, Deserialize)]
struct Seen {
    #[serde(flatten)]
    tool: Tool,
    title: Option<String>,
    /// the server's own word, shown to the admin and never trusted
    only_reads: Option<bool>,
    for_apps: bool,
    /// it came after the admin's last choice
    fresh: bool,
    /// characters nobody sees stand in its inputs
    hides: bool,
}

impl Tool {
    fn hash(&self) -> String {
        let all = json!([self.name, self.description, self.schema]);
        sha256_hex(all.to_string().as_bytes())
    }
}

pub fn name_ok(n: &str) -> bool {
    (1..=128).contains(&n.len())
        && n.bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'/' | b'-'))
}

/// A character the admin would not see, but a model reads.
fn hidden(c: char) -> bool {
    !matches!(c, '\n' | '\t') && crate::relaycard::unseen(c)
}

/// Take hidden characters out of the texts that only describe, before the admin sees them and before the hash: what is
/// ticked is what was seen. `false`: some stand in a name or a fixed value, where taking them out changes the call.
fn clear(v: &mut Value) -> bool {
    match v {
        Value::Object(o) => o.iter_mut().all(|(k, v)| match v {
            Value::String(t) if matches!(k.as_str(), "description" | "title" | "$comment") => {
                t.retain(|c| !hidden(c));
                true
            }
            v => !k.contains(hidden) && clear(v),
        }),
        Value::Array(a) => a.iter_mut().all(clear),
        Value::String(t) => !t.contains(hidden),
        _ => true,
    }
}

impl Seen {
    fn read(v: &Value) -> Option<Seen> {
        let text = |v: &Value| v.as_str().map(|t| t.replace(hidden, ""));
        let mut schema = v["inputSchema"].clone();
        let clear = clear(&mut schema);
        let sees = v["_meta"]["ui"]["visibility"].as_array();
        Some(Seen {
            tool: Tool {
                name: v["name"].as_str()?.into(),
                description: text(&v["description"]).unwrap_or_default(),
                schema,
            },
            title: text(&v["title"]),
            only_reads: v["annotations"]["readOnlyHint"].as_bool(),
            for_apps: sees.is_some_and(|s| !s.iter().any(|x| x == "model")),
            fresh: false,
            hides: !clear,
        })
    }

    /// Why this tool cannot be ticked.
    fn odd(&self) -> Option<&'static str> {
        if !name_ok(&self.tool.name) {
            Some("Its name has characters the relay does not pass on.")
        } else if self.for_apps {
            Some("It is made for an app, not for helpers.")
        } else if !self.tool.schema.is_object() || marks(&self.tool.schema).is_none() {
            Some("The description of its inputs breaks the MCP rules.")
        } else if self.hides {
            Some("Its inputs hold characters nobody can see.")
        } else {
            None
        }
    }
}

// ---------- header values (contract 4.3) ----------

type Mark = (Vec<String>, String);

/// The `x-mcp-header` marks, or `None` when they break the MCP rules.
pub fn marks(schema: &Value) -> Option<Vec<Mark>> {
    fn walk(node: &Value, path: &[String], out: &mut Vec<Mark>) -> bool {
        let Some(props) = node["properties"].as_object() else {
            return true;
        };
        props.iter().filter(|(_, p)| p.is_object()).all(|(k, p)| {
            let mut at = path.to_vec();
            at.push(k.clone());
            if let Some(m) = p.get("x-mcp-header") {
                let good = |m: &&str| {
                    !m.is_empty()
                        && m.bytes()
                            .all(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+.^_`|~-".contains(&b))
                };
                let kind = matches!(p["type"].as_str(), Some("string" | "integer" | "boolean"));
                match m.as_str().filter(good) {
                    Some(m) if kind => out.push((at.clone(), m.to_ascii_lowercase())),
                    _ => return false,
                }
            }
            walk(p, &at, out)
        })
    }
    /// every mark, also where no argument can be reached
    fn count(v: &Value) -> usize {
        match v {
            Value::Object(o) => {
                usize::from(o.contains_key("x-mcp-header")) + o.values().map(count).sum::<usize>()
            }
            Value::Array(a) => a.iter().map(count).sum(),
            _ => 0,
        }
    }
    let mut out = vec![];
    let names = |out: &[Mark]| {
        out.iter()
            .map(|m| m.1.clone())
            .collect::<HashSet<_>>()
            .len()
    };
    (walk(schema, &[], &mut out) && count(schema) == out.len() && names(&out) == out.len())
        .then_some(out)
}

/// A text as a header value: as it is when that is safe, else as base64.
pub fn header_value(t: &str) -> String {
    let plain = t.bytes().all(|b| (0x20..0x7f).contains(&b));
    if plain && t.trim() == t && !t.starts_with("=?") {
        return t.into();
    }
    let e = base64::engine::general_purpose::STANDARD.encode(t);
    format!("=?base64?{e}?=")
}

/// What a header value says; `None` when it cannot be read.
pub fn read_header(v: &str) -> Option<String> {
    let packed = v
        .strip_prefix("=?base64?")
        .and_then(|v| v.strip_suffix("?="));
    let Some(p) = packed else {
        return Some(v.into());
    };
    let raw = base64::engine::general_purpose::STANDARD.decode(p).ok()?;
    String::from_utf8(raw).ok()
}

/// One marked argument: its header, and its value as text.
pub struct Param {
    pub header: String,
    pub text: String,
    number: bool,
}

impl Param {
    /// The same value: a number may be written in another way.
    pub fn same(&self, sent: &str) -> bool {
        match read_header(sent) {
            Some(t) if self.number => {
                let whole = t.split_once('.');
                let whole = whole.filter(|(_, r)| !r.is_empty() && r.bytes().all(|b| b == b'0'));
                let t = whole.map_or(t.as_str(), |(w, _)| w);
                t.parse::<i64>().ok() == self.text.parse().ok()
            }
            t => t.as_deref() == Some(&self.text),
        }
    }
}

/// A marked whole number is too far for a header.
#[derive(Debug)]
pub struct TooFar;

/// The `Mcp-Param-*` of these arguments.
pub fn params_of(schema: &Value, args: &Value) -> Result<Vec<Param>, TooFar> {
    let mut out = vec![];
    for (path, mark) in marks(schema).unwrap_or_default() {
        let v = path.iter().try_fold(args, |v, k| v.get(k));
        let (text, number) = match v {
            Some(Value::String(s)) => (s.clone(), false),
            Some(Value::Bool(b)) => (b.to_string(), false),
            Some(Value::Number(n)) => {
                let whole = match (n.as_i64(), n.as_f64()) {
                    (Some(i), _) => i,
                    (None, Some(f)) if f.fract() != 0.0 => continue,
                    (None, Some(f)) if f.abs() <= FAR as f64 => f as i64,
                    _ => return Err(TooFar),
                };
                if whole.unsigned_abs() > FAR as u64 {
                    return Err(TooFar);
                }
                (whole.to_string(), true)
            }
            _ => continue,
        };
        out.push(Param {
            header: format!("mcp-param-{mark}"),
            text,
            number,
        });
    }
    Ok(out)
}

// ---------- the ticked copy ----------

fn open_copy(key: &Key, name: &str, url: &str, blob: &[u8]) -> Option<Tool> {
    shared::open(key, "tool", name, url, blob)
}

/// One ticked tool, or `None`. One that does not open (another address, another master key) is not ticked.
pub fn one(
    c: &Connection,
    key: &Key,
    name: &str,
    url: &str,
    tool: &str,
) -> rusqlite::Result<Option<Tool>> {
    let blob: Option<Vec<u8>> = c
        .query_row(
            "SELECT copy FROM mcp_shared_tools WHERE name=?1 AND tool=?2",
            [name, tool],
            |r| r.get(0),
        )
        .optional()?;
    let t = blob.and_then(|b| open_copy(key, name, url, &b));
    Ok(t.filter(|t| t.name == tool))
}

/// Every ticked tool in name order.
pub fn all(c: &Connection, key: &Key, name: &str, url: &str) -> rusqlite::Result<Vec<Tool>> {
    let blobs: Vec<Vec<u8>> = c
        .prepare("SELECT copy FROM mcp_shared_tools WHERE name=?1 ORDER BY tool")?
        .query_map([name], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    let open = |b: &Vec<u8>| open_copy(key, name, url, b);
    Ok(blobs.iter().filter_map(open).collect())
}

/// A new address or no server any more: what was ticked was another server's.
pub fn forget(c: &Connection, name: &str) -> rusqlite::Result<()> {
    c.execute("DELETE FROM mcp_shared_tools WHERE name=?1", [name])?;
    c.execute("DELETE FROM mcp_shared_look WHERE name=?1", [name])?;
    Ok(())
}

struct Look {
    newer: bool,
    at: i64,
    tools: Vec<Seen>,
}

fn last_look(c: &Connection, key: &Key, name: &str, url: &str) -> rusqlite::Result<Option<Look>> {
    let row: Option<(bool, i64, Vec<u8>)> = c
        .query_row(
            "SELECT newer,at,look FROM mcp_shared_look WHERE name=?1",
            [name],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()?;
    Ok(row.and_then(|(newer, at, b)| {
        let tools = shared::open(key, "look", name, url, &b)?;
        Some(Look { newer, at, tools })
    }))
}

/// Whether the server speaks the newer MCP (no sessions). Until the first look nothing is ticked and it does not count.
pub fn newer(c: &Connection, name: &str) -> rusqlite::Result<bool> {
    let n = c.query_row(
        "SELECT newer FROM mcp_shared_look WHERE name=?1",
        [name],
        |r| r.get(0),
    );
    Ok(n.optional()?.unwrap_or(true))
}

/// For the admin's list: how many are ticked, when the relay looked, and whether something differs from the ticked copy.
pub fn summary(c: &Connection, key: &Key, name: &str, url: &str) -> rusqlite::Result<Value> {
    let v = view(c, key, name, url)?;
    let items = v["items"].as_array().map(Vec::as_slice).unwrap_or(&[]);
    let on = items.iter().filter(|t| t["ticked"] == true).count();
    let differ = |t: &&Value| t["ticked"] == true && t["state"] != "same" || t["state"] == "new";
    Ok(
        json!({"ticked": on, "looked_at": v["looked_at"], "differ": items.iter().filter(differ).count()}),
    )
}

/// Every tool of the last look and of the ticked copy, side by side.
fn view(c: &Connection, key: &Key, name: &str, url: &str) -> rusqlite::Result<Value> {
    let look = last_look(c, key, name, url)?;
    let mut copy: HashMap<String, Tool> = all(c, key, name, url)?
        .into_iter()
        .map(|t| (t.name.clone(), t))
        .collect();
    let mut items = vec![];
    let show = |t: &Tool| json!({"name": t.name, "description": t.description, "inputSchema": t.schema, "hash": t.hash()});
    for s in look.iter().flat_map(|l| &l.tools) {
        let mut v = show(&s.tool);
        v["title"] = json!(s.title);
        v["only_reads"] = json!(s.only_reads);
        v["cannot"] = json!(s.odd());
        let was = copy.remove(&s.tool.name);
        v["ticked"] = was.is_some().into();
        v["state"] = match &was {
            Some(t) if t.hash() == s.tool.hash() => "same",
            Some(_) => "changed",
            None if s.fresh => "new",
            None => "not_ticked",
        }
        .into();
        if v["state"] == "changed" {
            v["ticked_as"] = was.as_ref().map(show).into();
        }
        items.push(v);
    }
    for t in copy.values() {
        let mut v = show(t);
        v["ticked"] = true.into();
        v["state"] = "gone".into();
        items.push(v);
    }
    items.sort_by(|a, b| a["name"].as_str().cmp(&b["name"].as_str()));
    Ok(
        json!({"name": name, "looked_at": look.as_ref().map(|l| l.at), "newer": look.map(|l| l.newer), "items": items}),
    )
}

// ---------- looking ----------

enum NoLook {
    /// the server said `401`
    Signin,
    Failed(&'static str),
}

const NOT_REACHED: &str = "The relay can't reach this server right now. Try again later.";
const TOO_LONG: &str = "The tool list of this server is too long for the relay.";

/// The server's own list, page by page. A newer server is tried first; one that does not know the question is older.
async fn fetch(peer: &Peer) -> Result<(bool, Vec<Value>), NoLook> {
    let meta = || json!({"_meta": wire::own_meta()});
    let q = wire::ask_msg("server/discover", meta());
    let said = wire::ask(peer, &wire::newer_headers("server/discover"), &q).await;
    if said.as_ref().is_some_and(|s| s.status == 401) {
        return Err(NoLook::Signin);
    }
    let newer = said.and_then(|s| s.result).is_some_and(|r| {
        let known = r["supportedVersions"].as_array();
        known.is_some_and(|v| v.iter().any(|x| x == wire::NEWER))
    });
    let opened = if newer {
        None
    } else {
        Some(wire::open(peer).await.map_err(|status| match status {
            401 => NoLook::Signin,
            _ => NoLook::Failed(NOT_REACHED),
        })?)
    };
    let headers = match &opened {
        None => wire::newer_headers("tools/list"),
        Some(o) => wire::older_headers(&o.version, o.session.as_deref()),
    };
    let got = pages(peer, &headers, newer).await;
    if opened.is_some_and(|o| o.session.is_some()) {
        let _ = peer.send(&headers, None).await; // the session was only for this look
    }
    got.map(|tools| (newer, tools))
}

async fn pages(
    peer: &Peer,
    headers: &[(String, String)],
    newer: bool,
) -> Result<Vec<Value>, NoLook> {
    let (mut tools, mut cursor, mut bytes) = (vec![], None::<String>, 0);
    for _ in 0..PAGES_MAX {
        let mut p = if newer {
            json!({"_meta": wire::own_meta()})
        } else {
            json!({})
        };
        if let Some(c) = &cursor {
            p["cursor"] = c.as_str().into();
        }
        let said = wire::ask(peer, headers, &wire::ask_msg("tools/list", p)).await;
        let said = said.ok_or(NoLook::Failed(NOT_REACHED))?;
        if said.status == 401 {
            return Err(NoLook::Signin);
        }
        let mut r = said.result.ok_or(NoLook::Failed(NOT_REACHED))?;
        let Value::Array(page) = r["tools"].take() else {
            return Err(NoLook::Failed(NOT_REACHED));
        };
        bytes += page.iter().map(|t| t.to_string().len()).sum::<usize>();
        tools.extend(page);
        if tools.len() > TOOLS_MAX || bytes > LOOK_BYTES {
            return Err(NoLook::Failed(TOO_LONG));
        }
        cursor = r["nextCursor"].as_str().map(str::to_string);
        if cursor.is_none() {
            return Ok(tools);
        }
    }
    Err(NoLook::Failed(TOO_LONG))
}

/// Look at the tools and keep what was seen. The ticked copy stays as it is.
pub async fn look(app: &AppState, name: &str) -> Res<()> {
    let away = || conflict(NOT_REACHED);
    let sign_in = || conflict("Sign in to this server first.");
    let why = |w: Why| match w {
        Why::NotThere => not_found("No such server."),
        Why::SigninNeeded => sign_in(),
        _ => away(),
    };
    for again in [true, false] {
        let access = shared::access_even_off(app, name).await.map_err(why)?;
        let at = shared::place(&app.db.lock().unwrap(), name)?;
        let (url, signin_id) = at.ok_or_else(|| not_found("No such server."))?;
        if signin_id.as_deref() != Some(&access.signin_id) {
            return Err(away());
        }
        let mut hide = shared::hidden(app, name);
        hide.push(access.bare().into());
        let whole = async {
            let peer = Peer::dial(app, &url, access.clone()).await;
            fetch(&peer.map_err(|_| NoLook::Failed(NOT_REACHED))?).await
        };
        let got = tokio::time::timeout(LOOK, whole).await;
        match got.unwrap_or(Err(NoLook::Failed(NOT_REACHED))) {
            Ok((newer, tools)) => {
                return keep_look(app, name, &url, &signin_id, newer, tools, &hide)
            }
            Err(NoLook::Failed(words)) => return Err(conflict(words)),
            Err(NoLook::Signin) => match shared::after_401(app, name, access).await {
                After401::Renewed if again => {}
                After401::Unreachable => return Err(away()),
                _ => return Err(sign_in()),
            },
        }
    }
    Err(sign_in())
}

fn keep_look(
    app: &AppState,
    name: &str,
    url: &str,
    signin_id: &Option<String>,
    newer: bool,
    tools: Vec<Value>,
    hide: &[String],
) -> Res<()> {
    let mut names = HashSet::new();
    // a server may write the sign-in it was sent into a description; hidden characters in it are gone by now
    let read = |v: Value| {
        let mut s = json!(Seen::read(&v)?);
        shared::hide(&mut s, hide);
        serde_json::from_value::<Seen>(s).ok()
    };
    let mut seen: Vec<Seen> = tools.into_iter().filter_map(read).collect();
    seen.retain(|s| names.insert(s.tool.name.clone())); // a name twice: the first counts
    let c = app.db.lock().unwrap();
    // another address or account meanwhile: this list is not theirs
    if shared::place(&c, name)?.as_ref() != Some(&(url.to_string(), signin_id.clone())) {
        return Err(conflict("The server was changed meanwhile. Look again."));
    }
    if let Some(before) = last_look(&c, &app.key, name, url)? {
        let known: HashMap<&str, bool> = before
            .tools
            .iter()
            .map(|s| (s.tool.name.as_str(), s.fresh))
            .collect();
        for s in &mut seen {
            s.fresh = known.get(s.tool.name.as_str()).copied().unwrap_or(true);
        }
    }
    save_look(&c, &app.key, name, url, newer, now(), &seen)?;
    Ok(())
}

fn save_look(
    c: &Connection,
    key: &Key,
    name: &str,
    url: &str,
    newer: bool,
    at: i64,
    seen: &[Seen],
) -> rusqlite::Result<()> {
    let blob = shared::seal(key, "look", name, url, &seen);
    c.execute(
        "INSERT OR REPLACE INTO mcp_shared_look(name,newer,at,look) VALUES(?1,?2,?3,?4)",
        params![name, newer, at, blob],
    )
    .map(|_| ())
}

/// Look at every server in use whose last look is a day old.
pub async fn tick(app: &AppState) {
    let due: Vec<String> = {
        let c = app.db.lock().unwrap();
        c.prepare(
            "SELECT s.name FROM mcp_shared s JOIN mcp_shared_look l ON l.name=s.name
             WHERE s.is_on=1 AND s.signin IS NOT NULL AND l.at<=?1
               AND EXISTS(SELECT 1 FROM mcp_shared_tools t WHERE t.name=s.name) ORDER BY s.name",
        )
        .and_then(|mut st| st.query_map([now() - LOOK_EVERY], |r| r.get(0))?.collect())
        .unwrap_or_else(|e| {
            tracing::warn!("shared MCP servers: cannot read whose tools to look at: {e}");
            vec![]
        })
    };
    for name in due {
        let tried = app.mcp_shared.looked.lock().unwrap().get(&name).copied();
        if tried.is_some_and(|t| now() < t + LOOK_AGAIN) {
            continue;
        }
        app.mcp_shared
            .looked
            .lock()
            .unwrap()
            .insert(name.clone(), now());
        if look(app, &name).await.is_err() {
            tracing::warn!("the tools of the shared MCP server {name} could not be compared today");
        }
    }
}

/// The background look. Without a server in use it is one small question to the database.
pub fn spawn(app: AppState) {
    tokio::spawn(async move {
        loop {
            tokio::select! {
                _ = tokio::time::sleep(Duration::from_secs(600)) => {}
                _ = app.stopping() => return,
            }
            tick(&app).await;
        }
    });
}

// ---------- admin routes ----------

fn url_of(c: &Connection, name: &str) -> Res<String> {
    let at = shared::place(c, name)?;
    Ok(at.ok_or_else(|| not_found("No such server."))?.0)
}

/// GET: the last look and the ticked copy.
pub async fn admin_get(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let c = app.db.lock().unwrap();
    let url = url_of(&c, &name)?;
    Ok(Json(view(&c, &app.key, &name, &url)?))
}

/// POST: look at the server's tools now. It works while the server is off: a new one is looked at first.
pub async fn admin_look(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    look(&app, &name).await?;
    let c = app.db.lock().unwrap();
    let url = url_of(&c, &name)?;
    Ok(Json(view(&c, &app.key, &name, &url)?))
}

/// PUT `{tools: [{name, hash}], had?}`: exactly these are ticked from now on. `hash` says which text the admin saw, so a
/// description that changed since is never ticked unseen. `had`: what was ticked on the admin's page; when that is not
/// so any more nothing changes, so an old page never turns a tool back on.
pub async fn admin_put(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(name): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    auth::admin(&app, &h)?;
    let v = parse_body(&body)?;
    let odd = || invalid("`tools` is a list of {name, hash}, each tool once.");
    let picks = v["tools"].as_array().ok_or_else(odd)?;
    let c = app.db.lock().unwrap();
    let url = url_of(&c, &name)?;
    let look = last_look(&c, &app.key, &name, &url)?;
    let had = all(&c, &app.key, &name, &url)?;
    let changed = || conflict("A tool changed since you looked at the list. Look again.");
    if !v["had"].is_null() {
        let before = v["had"].as_array().ok_or_else(odd)?;
        let same = |t: &Tool| {
            let hash = t.hash();
            before
                .iter()
                .any(|p| p["name"] == t.name && p["hash"] == hash)
        };
        if before.len() != had.len() || !had.iter().all(same) {
            return Err(changed());
        }
    }
    let (mut take, mut names) = (vec![], HashSet::new());
    for p in picks {
        let (Some(n), Some(hash)) = (p["name"].as_str(), p["hash"].as_str()) else {
            return Err(odd());
        };
        if !names.insert(n) {
            return Err(odd());
        }
        let fits = |t: &Tool| t.name == n && t.hash() == hash;
        let seen = look.iter().flat_map(|l| &l.tools).find(|s| fits(&s.tool));
        let tool = match (seen, had.iter().find(|t| fits(t))) {
            (_, Some(t)) => t.clone(),
            (Some(s), None) => match s.odd() {
                None => s.tool.clone(),
                Some(why) => return Err(invalid(format!("{n} cannot be allowed. {why}"))),
            },
            (None, None) => return Err(changed()),
        };
        take.push(tool);
    }
    let bytes: usize = take.iter().map(|t| json!(t).to_string().len()).sum();
    if take.len() > TICKED_MAX || bytes > TICKED_BYTES {
        return Err(invalid(
            "These are too many tools for one server: at most 200, and 512 KB of descriptions.",
        ));
    }
    let tx = c.unchecked_transaction()?;
    tx.execute("DELETE FROM mcp_shared_tools WHERE name=?1", [&name])?;
    for t in &take {
        let blob = shared::seal(&app.key, "tool", &name, &url, t);
        tx.execute(
            "INSERT INTO mcp_shared_tools(name,tool,copy) VALUES(?1,?2,?3)",
            params![name, t.name, blob],
        )?;
    }
    if let Some(mut l) = look {
        l.tools.iter_mut().for_each(|s| s.fresh = false);
        save_look(&tx, &app.key, &name, &url, l.newer, l.at, &l.tools)?;
    }
    let n = take.len();
    shared::say(
        &tx,
        "admin",
        &format!("Shared server {name}: {n} tools allowed"),
    );
    tx.commit()?;
    crate::mcpcall::look_again(&app, &c);
    Ok(Json(view(&c, &app.key, &name, &url)?))
}
