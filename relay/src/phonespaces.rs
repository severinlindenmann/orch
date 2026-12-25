//! Spaces on the phone (ORCH-4228, relay-api.md `PUT /v1/me/spaces`): the short list of a workspace's open Spaces
//! (name, icon, goal, end date, counts, the ticket id of its chat), kept per workspace and handed only to the phones
//! that have this workspace on their list (`spaces` of `GET /v1/phone/workspaces`). Never a to-do, a note or a file:
//! any other field is refused. Applied at once: no pending change, no refresh-hint, not part of `workspaces.json`.
use crate::error::*;
use crate::state::AppState;
use crate::util::*;
use axum::body::Bytes;
use axum::extract::State;
use axum::http::HeaderMap;
use axum::Json;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Map, Value};

pub const MAX_SPACES: usize = 30;
const MAX_NAME: usize = 80;
const MAX_GOAL: usize = 300;
const MAX_ICON: usize = 16;
const MAX_COUNT: u64 = 100_000;
const FIELDS: [&str; 9] = [
    "id", "name", "icon", "goal", "ends", "open", "done", "working", "chat",
];

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    // sealed at rest like messages (crypto.md section 2)
    for col in ["spaces BLOB", "spaces_at INTEGER"] {
        crate::store::add_column(c, "workspaces", col)?;
    }
    Ok(())
}

/// Characters that show nothing or turn the text around: never in a name the phone shows.
fn hidden(ch: char) -> bool {
    ch.is_control()
        || matches!(ch, '\u{AD}' | '\u{34F}' | '\u{61C}' | '\u{115F}' | '\u{1160}' | '\u{180E}' | '\u{3164}' | '\u{E0000}'..='\u{E007F}' | '\u{200B}' | '\u{200E}' | '\u{200F}' | '\u{2028}'..='\u{202E}' | '\u{2060}'..='\u{2069}' | '\u{FEFF}')
}

/// One line of plain text of 1 to `max` characters.
fn line(o: &Map<String, Value>, key: &str, max: usize) -> Result<String, String> {
    let s = o.get(key).and_then(Value::as_str).unwrap_or_default();
    if s.trim().is_empty() || s.chars().count() > max || s.chars().any(hidden) {
        return Err(format!(
            "A Space's `{key}` is one line of 1 to {max} characters."
        ));
    }
    Ok(s.into())
}

fn id_ok(s: &str, prefix: &str) -> bool {
    s.strip_prefix(prefix).is_some_and(|r| {
        (6..=16).contains(&r.len())
            && r.bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
    })
}

fn date_ok(s: &str) -> bool {
    s.len() == 10
        && s.bytes().enumerate().all(|(i, b)| {
            if i == 4 || i == 7 {
                b == b'-'
            } else {
                b.is_ascii_digit()
            }
        })
}

fn check_item(v: &Value) -> Result<Value, String> {
    let o = v
        .as_object()
        .ok_or("Each Space is an object with id and name.")?;
    if let Some(k) = o.keys().find(|k| !FIELDS.contains(&k.as_str())) {
        let k: String = k.chars().filter(|c| !hidden(*c)).take(40).collect();
        return Err(format!("A Space has no field `{k}`."));
    }
    let mut out = Map::new();
    let id = o.get("id").and_then(Value::as_str).unwrap_or_default();
    if !id_ok(id, "s_") {
        return Err("A Space's `id` is s_ and 6 to 16 letters and digits.".into());
    }
    out.insert("id".into(), id.into());
    out.insert("name".into(), line(o, "name", MAX_NAME)?.into());
    for (key, max) in [("icon", MAX_ICON), ("goal", MAX_GOAL)] {
        if o.contains_key(key) {
            out.insert(key.into(), line(o, key, max)?.into());
        }
    }
    if let Some(e) = o.get("ends") {
        let e = e.as_str().filter(|s| date_ok(s));
        out.insert(
            "ends".into(),
            e.ok_or("A Space's `ends` is YYYY-MM-DD.")?.into(),
        );
    }
    for key in ["open", "done", "working"] {
        let n = o.get(key).and_then(Value::as_u64);
        let n = n
            .filter(|n| *n <= MAX_COUNT)
            .ok_or_else(|| format!("A Space's `{key}` is a number from 0 to {MAX_COUNT}."))?;
        out.insert(key.into(), n.into());
    }
    if let Some(t) = o.get("chat") {
        let t = t.as_str().filter(|s| id_ok(s, "t_"));
        out.insert(
            "chat".into(),
            t.ok_or("A Space's `chat` is a ticket id.")?.into(),
        );
    }
    Ok(Value::Object(out))
}

/// The whole list of a `PUT` body, checked before anything is stored.
pub fn parse(v: &Value) -> Res<Vec<Value>> {
    let o = v
        .as_object()
        .filter(|o| o.len() == 1)
        .ok_or_else(|| invalid("Send `items` on its own."))?;
    let items = o
        .get("items")
        .and_then(Value::as_array)
        .ok_or_else(|| invalid("`items` must be a list."))?;
    if items.len() > MAX_SPACES {
        return Err(invalid(format!("At most {MAX_SPACES} Spaces.")));
    }
    let out: Vec<Value> = items
        .iter()
        .map(|i| check_item(i).map_err(invalid))
        .collect::<Res<_>>()?;
    let mut ids: Vec<&str> = out.iter().filter_map(|i| i["id"].as_str()).collect();
    ids.sort_unstable();
    if ids.windows(2).any(|w| w[0] == w[1]) {
        return Err(invalid("Each Space only once."));
    }
    Ok(out)
}

fn aad(ws: &str) -> String {
    format!("spaces:{ws}")
}

/// `PUT /v1/me/spaces`: replaces this workspace's list (`[]` clears it).
pub async fn put(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let me = crate::auth::workspace(&c, &h)?;
    let items = parse(&crate::api::parse_body(&body)?)?;
    let at = now();
    let plain = serde_json::to_vec(&items).unwrap_or_else(|_| b"[]".to_vec());
    let sealed = crate::crypto::seal(&app.key, &aad(&me), &plain);
    c.execute(
        "UPDATE workspaces SET spaces=?2, spaces_at=?3 WHERE id=?1",
        params![me, sealed, at],
    )?;
    Ok(Json(json!({"items": items, "updated_at": fmt_time(at)})))
}

/// Adds `spaces` to a phone's workspace item (only phones with this workspace on their list call this). A stored
/// list that does not open or no longer reads as a list counts as none.
pub fn add_to_phone_card(c: &Connection, key: &crate::crypto::Key, card: &mut Value) {
    let id = card["id"].as_str().unwrap_or_default().to_string();
    let stored: Option<Vec<u8>> = c
        .query_row("SELECT spaces FROM workspaces WHERE id=?1", [&id], |r| {
            r.get(0)
        })
        .optional()
        .ok()
        .flatten()
        .flatten();
    card["spaces"] = stored
        .and_then(|p| crate::crypto::open(key, &aad(&id), &p))
        .and_then(|p| serde_json::from_slice::<Value>(&p).ok())
        .filter(Value::is_array)
        .unwrap_or_else(|| json!([]));
}

#[cfg(test)]
mod tests {
    use super::*;

    fn with(key: &str, v: Value) -> Value {
        let mut s = json!({"id": "s_trip2027", "name": "World Trip 2027", "open": 4, "done": 2, "working": 1});
        s[key] = v;
        s
    }

    #[test]
    fn items_are_checked() {
        for ok in [
            with("goal", json!("Ten weeks, three continents")),
            with("icon", json!("👨‍👩‍👧")),
            with("ends", json!("2027-09-30")),
            with("chat", json!("t_ab12cd")),
        ] {
            assert!(check_item(&ok).is_ok(), "{ok}");
        }
        for bad in [
            with("notes", json!("private")),
            with("files", json!([])),
            with("todos", json!(["Book"])),
            with("id", json!("t_trip2027")),
            with("name", json!("")),
            with("name", json!("a\nb")),
            with("name", json!("a\u{202e}b")),
            with("name", json!("a\u{e0041}b")),
            with("name", json!("x".repeat(81))),
            with("goal", json!("x".repeat(301))),
            with("ends", json!("soon")),
            with("open", json!(-1)),
            with("open", json!("4")),
            with("chat", json!("https://x.example")),
        ] {
            assert!(check_item(&bad).is_err(), "{bad}");
        }
        assert!(
            parse(&json!({"items": [with("open", json!(1)), with("open", json!(2))]})).is_err()
        );
    }
}
