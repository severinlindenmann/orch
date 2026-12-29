//! Start tab pins (ORCH-3542, relay-api.md `PUT /v1/me/pins`): what the person pinned in Publish, kept per workspace
//! and handed only to the phones that have this workspace on their list (`pins` of `GET /v1/phone/workspaces`),
//! next to the dashboard address the relay admin set (`dashboard_url`, ORCH-3439). Applied at once: no pending
//! change, no refresh-hint, not part of `workspaces.json`.
use crate::error::*;
use crate::state::AppState;
use crate::util::*;
use axum::body::Bytes;
use axum::extract::State;
use axum::http::HeaderMap;
use axum::Json;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};

pub const MAX_PINS: usize = 50;
const MAX_TITLE: usize = 80;
const MAX_URL: usize = 2048;

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    // `pins` is sealed at rest like messages (crypto.md section 2): a file pin's link carries its key
    for col in ["pins BLOB", "pins_at INTEGER"] {
        crate::store::add_column(c, "workspaces", col)?;
    }
    Ok(())
}

fn is_loopback(u: &url::Url) -> bool {
    match u.host() {
        Some(url::Host::Domain(d)) => d == "localhost",
        Some(url::Host::Ipv4(a)) => a == std::net::Ipv4Addr::LOCALHOST,
        Some(url::Host::Ipv6(a)) => a == std::net::Ipv6Addr::LOCALHOST,
        None => false,
    }
}

/// One pin as stored: `{kind, title, url}`, nothing else. `url` is `https://…` (or `http://` to this computer only,
/// for local tests), with no user part; the title is one line of plain text.
fn check_item(v: &Value) -> Result<Value, String> {
    let o = v.as_object().ok_or("Each pin is {kind, title, url}.")?;
    if o.keys()
        .any(|k| !matches!(k.as_str(), "kind" | "title" | "url"))
    {
        return Err("A pin has only kind, title and url.".into());
    }
    let kind = o.get("kind").and_then(Value::as_str).unwrap_or_default();
    if !matches!(kind, "file" | "app") {
        return Err("A pin's `kind` is file or app.".into());
    }
    let title = o.get("title").and_then(Value::as_str).unwrap_or_default();
    let n = title.chars().count();
    if !(1..=MAX_TITLE).contains(&n)
        || title.chars().any(char::is_control)
        || title.trim().is_empty()
    {
        return Err(format!(
            "A pin's `title` is one line of 1 to {MAX_TITLE} characters."
        ));
    }
    let raw = o.get("url").and_then(Value::as_str).unwrap_or_default();
    let bad = "A pin's `url` is an https address (no user part).";
    if raw.len() > MAX_URL || raw.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return Err(bad.into());
    }
    let u = url::Url::parse(raw).map_err(|_| bad.to_string())?;
    let ok_scheme = u.scheme() == "https" || (u.scheme() == "http" && is_loopback(&u));
    if !ok_scheme || u.host().is_none() || !u.username().is_empty() || u.password().is_some() {
        return Err(bad.into());
    }
    Ok(json!({"kind": kind, "title": title, "url": raw}))
}

/// The whole list of a `PUT` body, checked before anything is stored.
pub fn parse(v: &Value) -> Res<Vec<Value>> {
    let o = v
        .as_object()
        .ok_or_else(|| invalid("Send {\"items\": [{kind, title, url}]}."))?;
    if o.len() != 1 {
        return Err(invalid("Send `items` on its own."));
    }
    let items = o
        .get("items")
        .and_then(Value::as_array)
        .ok_or_else(|| invalid("`items` must be a list."))?;
    if items.len() > MAX_PINS {
        return Err(invalid(format!("At most {MAX_PINS} pins.")));
    }
    items
        .iter()
        .map(|i| check_item(i).map_err(invalid))
        .collect()
}

fn aad(ws: &str) -> String {
    format!("pins:{ws}")
}

/// `PUT /v1/me/pins`: replaces this workspace's list (`[]` clears it).
pub async fn put(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let me = crate::auth::workspace(&c, &h)?;
    let items = parse(&crate::api::parse_body(&body)?)?;
    let at = now();
    let plain = serde_json::to_vec(&items).unwrap_or_else(|_| b"[]".to_vec());
    let sealed = crate::crypto::seal(&app.key, &aad(&me), &plain);
    c.execute(
        "UPDATE workspaces SET pins=?2, pins_at=?3 WHERE id=?1",
        params![me, sealed, at],
    )?;
    Ok(Json(json!({"items": items, "updated_at": fmt_time(at)})))
}

/// Adds `dashboard_url` and `pins` to a phone's workspace item (only phones with this workspace on their list
/// call this). A stored list that does not open or no longer reads as a list counts as none.
pub fn add_to_phone_card(c: &Connection, key: &crate::crypto::Key, card: &mut Value) {
    let id = card["id"].as_str().unwrap_or_default().to_string();
    let row: Option<(Option<String>, Option<Vec<u8>>)> = c
        .query_row(
            "SELECT dashboard_url, pins FROM workspaces WHERE id=?1",
            [&id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()
        .ok()
        .flatten();
    let (dash, pins) = row.unwrap_or((None, None));
    card["dashboard_url"] = dash.into();
    card["pins"] = pins
        .and_then(|p| crate::crypto::open(key, &aad(&id), &p))
        .and_then(|p| serde_json::from_slice::<Value>(&p).ok())
        .filter(Value::is_array)
        .unwrap_or_else(|| json!([]));
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn items_are_checked() {
        let ok = json!({"kind": "file", "title": "Q3", "url": "https://pub.example/f/f_ab#k=Kk"});
        assert!(check_item(&ok).is_ok());
        assert!(check_item(
            &json!({"kind": "app", "title": "B", "url": "http://127.0.0.1:8080/a/b/"})
        )
        .is_ok());
        for bad in [
            json!({"kind": "link", "title": "x", "url": "https://a.example/"}),
            json!({"kind": "app", "title": "", "url": "https://a.example/"}),
            json!({"kind": "app", "title": "a\nb", "url": "https://a.example/"}),
            json!({"kind": "app", "title": "x".repeat(81), "url": "https://a.example/"}),
            json!({"kind": "app", "title": "x", "url": "http://a.example/"}),
            json!({"kind": "app", "title": "x", "url": "javascript:alert(1)"}),
            json!({"kind": "app", "title": "x", "url": "https://u:p@a.example/"}),
            json!({"kind": "app", "title": "x", "url": "https://a.example/ x"}),
            json!({"kind": "app", "title": "x", "url": "https://a.example/", "more": 1}),
        ] {
            assert!(check_item(&bad).is_err(), "{bad}");
        }
    }
}
