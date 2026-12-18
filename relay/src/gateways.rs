//! Model gateways the relay admin shares (ORCH-4377, part 3 of ORCH-3949): a gateway is a name, a kind, an https
//! address, the gateway's model names and optional plain headers; each workspace that may use it gets ONE key of
//! its own. A workspace's refresh (`GET /v1/refresh`) carries only its own key, as the json credential
//! `gateway-<name>` the workspace's Usage adopts by itself (orch.gateway reads the same shape). No key for a
//! workspace = nothing sent; revoking is deleting the key, and the next refresh removes it there.
//!
//! At rest: the headers are sealed with the master key (AAD `gatewayhead:<name>`, they may carry a tenant or
//! project value), each key sealed per gateway AND workspace (AAD `gatewaykey:<name>:<ws>`), so a key copied to
//! another row does not open. Sign-in headers are refused: the key is the only secret and goes in its own place.
//! The admin list shows the address, the kind, the model names, the header NAMES and which workspaces have a key;
//! never a key or a header value. Every save, key set and revoke is a line in the relay's history.
use crate::crypto::{self, Key};
use crate::error::*;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Map, Value};
use std::net::IpAddr;

type GatewayRow = (String, String, String, String, Vec<u8>, Vec<u8>);

pub const KINDS: [&str; 4] = ["anthropic", "databricks", "foundry", "openai"];
const MODELS: [&str; 3] = ["opus", "sonnet", "haiku"];
/// The credential name a workspace gets: `gateway-<name>` (a key-store name: at most 64 characters).
pub const PREFIX: &str = "gateway-";
const NAME_MAX: usize = 64 - PREFIX.len();
const URL_MAX: usize = 512;
const TOKEN_MAX: usize = 4096;
const HEADERS_MAX: usize = 16;
/// Headers that sign in or that the HTTP client sets itself: never kept, the key is the only secret.
const REFUSED_HEADERS: [&str; 9] = [
    "authorization",
    "proxy-authorization",
    "x-api-key",
    "api-key",
    "cookie",
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
];
/// Databricks' own setup for coding agents sends it (the workspace's Usage adds the same to its own gateways).
const DATABRICKS_HEADER: (&str, &str) = ("x-databricks-use-coding-agent-mode", "true");

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS gateways(name TEXT PRIMARY KEY, kind TEXT NOT NULL, url TEXT NOT NULL,
            models TEXT NOT NULL, headers BLOB NOT NULL, updated_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS gateway_keys(name TEXT NOT NULL, ws TEXT NOT NULL, token BLOB NOT NULL,
            set_at INTEGER NOT NULL, PRIMARY KEY(name, ws));",
    )
}

fn head_aad(name: &str) -> String {
    format!("gatewayhead:{name}")
}

fn key_aad(name: &str, ws: &str) -> String {
    format!("gatewaykey:{name}:{ws}")
}

pub fn valid_name(n: &str) -> bool {
    let ok = |c: char| c.is_ascii_alphanumeric() || c == '_' || c == '-' || c == '.';
    !n.is_empty()
        && n.len() <= NAME_MAX
        && n.starts_with(|c: char| c.is_ascii_alphanumeric())
        && n.chars().all(ok)
}

fn model_ok(m: &str) -> bool {
    let ok = |c: char| c.is_ascii_alphanumeric() || "._:/@-".contains(c);
    !m.is_empty()
        && m.len() <= 128
        && m.starts_with(|c: char| c.is_ascii_alphanumeric())
        && m.chars().all(ok)
}

/// The address, checked from the relay: https only, a plain address (no login, ? or #), and never this computer,
/// a private or a link-local address written as a number or as localhost. A host NAME is not looked up: the relay
/// never calls the gateway, the workspaces do, and a private-network name (like our own gateway's) is fine.
pub fn check_url(raw: &str) -> Res<String> {
    let s = raw.trim().trim_end_matches('/');
    let bad = || {
        invalid("`url` must be the gateway's https address, such as https://gateway.example.com.")
    };
    if s.is_empty() || s.len() > URL_MAX || s.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return Err(bad());
    }
    let u = url::Url::parse(s).map_err(|_| bad())?;
    if u.scheme() != "https" {
        return Err(invalid("`url` must start with https://."));
    }
    if !u.username().is_empty()
        || u.password().is_some()
        || u.query().is_some()
        || u.fragment().is_some()
    {
        return Err(invalid(
            "`url` must be a plain address, without a login, ? or #.",
        ));
    }
    let local =
        || invalid("`url` must not point to this computer, a private or a link-local address.");
    match u.host() {
        None => return Err(bad()),
        Some(url::Host::Ipv4(a)) => {
            if !crate::subs_push::public_ip(IpAddr::V4(a)) {
                return Err(local());
            }
        }
        Some(url::Host::Ipv6(a)) => {
            if !crate::subs_push::public_ip(IpAddr::V6(a)) {
                return Err(local());
            }
        }
        Some(url::Host::Domain(d)) => {
            let d = d.trim_end_matches('.').to_ascii_lowercase();
            if d == "localhost" || d.ends_with(".localhost") || !d.contains('.') {
                return Err(local());
            }
        }
    }
    Ok(s.to_string())
}

/// `{kind, url, models, headers}` from the admin, checked the way a workspace reads it (orch.gateway.parse).
pub fn check_spec(v: &Value) -> Res<(String, String, Value, Map<String, Value>)> {
    let kind = v["kind"]
        .as_str()
        .unwrap_or("anthropic")
        .trim()
        .to_ascii_lowercase();
    if !KINDS.contains(&kind.as_str()) {
        return Err(invalid(format!(
            "`kind` must be one of {}.",
            KINDS.join(", ")
        )));
    }
    let url = check_url(v["url"].as_str().unwrap_or(""))?;
    let mut models = Map::new();
    match &v["models"] {
        Value::Null => {}
        Value::Object(m) => {
            for (k, val) in m {
                let name = val.as_str().unwrap_or("").trim();
                if !MODELS.contains(&k.as_str()) {
                    return Err(invalid("`models` names only opus, sonnet and haiku."));
                }
                if name.is_empty() {
                    continue;
                }
                if !model_ok(name) {
                    return Err(invalid(format!(
                        "`models.{k}` is not a model name a gateway could know."
                    )));
                }
                models.insert(k.clone(), name.into());
            }
        }
        _ => {
            return Err(invalid(
                "`models` must be an object such as {\"sonnet\": \"<gateway model name>\"}.",
            ))
        }
    }
    if models.is_empty() && kind != "openai" {
        return Err(invalid(
            "Name at least one model the gateway has: `models.sonnet` for example.",
        ));
    }
    let mut headers = Map::new();
    match &v["headers"] {
        Value::Null => {}
        Value::Object(m) => {
            if m.len() > HEADERS_MAX {
                return Err(invalid("At most 16 headers."));
            }
            for (k, val) in m {
                let ok_name = !k.is_empty()
                    && k.len() <= 64
                    && k.starts_with(|c: char| c.is_ascii_alphabetic())
                    && k.chars().all(|c| c.is_ascii_alphanumeric() || c == '-');
                if !ok_name {
                    return Err(invalid("A header name uses letters, digits and dashes."));
                }
                if REFUSED_HEADERS.contains(&k.to_ascii_lowercase().as_str()) {
                    return Err(invalid(format!(
                        "The header {k} signs in or is set by the client: give the key per workspace instead."
                    )));
                }
                let Some(t) = val
                    .as_str()
                    .filter(|t| t.len() <= 256 && t.chars().all(|c| (' '..='~').contains(&c)))
                else {
                    return Err(invalid(format!(
                        "The value of the header {k} must be one short line of text."
                    )));
                };
                headers.insert(k.to_ascii_lowercase(), t.into());
            }
        }
        _ => return Err(invalid("`headers` must be an object of plain headers.")),
    }
    if kind == "databricks" && !headers.contains_key(DATABRICKS_HEADER.0) {
        headers.insert(DATABRICKS_HEADER.0.into(), DATABRICKS_HEADER.1.into());
    }
    Ok((kind, url, Value::Object(models), headers))
}

/// One gateway key: one short line.
pub fn check_token(v: &Value) -> Res<String> {
    let t = v["token"].as_str().unwrap_or("").trim();
    if t.is_empty() || t.len() > TOKEN_MAX || t.chars().any(|c| c.is_control()) {
        return Err(invalid(
            "`token` must be the gateway key for this workspace.",
        ));
    }
    Ok(t.to_string())
}

pub fn exists(c: &Connection, name: &str) -> rusqlite::Result<bool> {
    c.query_row(
        "SELECT EXISTS(SELECT 1 FROM gateways WHERE name=?1)",
        [name],
        |r| r.get(0),
    )
}

/// The workspaces that have a key for `name`.
pub fn key_ws(c: &Connection, name: &str) -> rusqlite::Result<Vec<String>> {
    c.prepare("SELECT ws FROM gateway_keys WHERE name=?1 ORDER BY ws")?
        .query_map([name], |r| r.get(0))?
        .collect()
}

pub fn put(c: &Connection, key: &Key, name: &str, spec: &Value) -> Res<bool> {
    let (kind, url, models, mut headers) = check_spec(spec)?;
    let new = !exists(c, name)?;
    // no `headers` field (the admin page has none): a change keeps the headers set before
    if !new && spec.get("headers").is_none() {
        let blob: Vec<u8> =
            c.query_row("SELECT headers FROM gateways WHERE name=?1", [name], |r| {
                r.get(0)
            })?;
        if let Some(old) = crypto::open(key, &head_aad(name), &blob)
            .and_then(|b| serde_json::from_slice::<Map<String, Value>>(&b).ok())
        {
            for (k, v) in old {
                // the Databricks header was added for that kind only: another kind drops it
                if kind != "databricks" && k == DATABRICKS_HEADER.0 {
                    continue;
                }
                headers.entry(k).or_insert(v);
            }
        }
    }
    let head = crypto::seal(
        key,
        &head_aad(name),
        &serde_json::to_vec(&Value::Object(headers)).unwrap(),
    );
    c.execute(
        "INSERT INTO gateways(name,kind,url,models,headers,updated_at) VALUES(?1,?2,?3,?4,?5,?6)
         ON CONFLICT(name) DO UPDATE SET kind=?2, url=?3, models=?4, headers=?5, updated_at=?6",
        params![
            name,
            kind,
            url,
            models.to_string(),
            head,
            crate::util::now()
        ],
    )?;
    Ok(new)
}

/// Deletes the gateway and every key of it; the workspaces that had a key. None when there was no such gateway.
pub fn remove(c: &Connection, name: &str) -> rusqlite::Result<Option<Vec<String>>> {
    let had = key_ws(c, name)?;
    if c.execute("DELETE FROM gateways WHERE name=?1", [name])? == 0 {
        return Ok(None);
    }
    c.execute("DELETE FROM gateway_keys WHERE name=?1", [name])?;
    Ok(Some(had))
}

pub fn set_key(
    c: &Connection,
    key: &Key,
    name: &str,
    ws: &str,
    token: &str,
) -> rusqlite::Result<bool> {
    let new: bool = c.query_row(
        "SELECT NOT EXISTS(SELECT 1 FROM gateway_keys WHERE name=?1 AND ws=?2)",
        params![name, ws],
        |r| r.get(0),
    )?;
    let blob = crypto::seal(key, &key_aad(name, ws), token.as_bytes());
    c.execute(
        "INSERT INTO gateway_keys(name,ws,token,set_at) VALUES(?1,?2,?3,?4)
         ON CONFLICT(name,ws) DO UPDATE SET token=?3, set_at=?4",
        params![name, ws, blob, crate::util::now()],
    )?;
    Ok(new)
}

pub fn remove_key(c: &Connection, name: &str, ws: &str) -> rusqlite::Result<bool> {
    Ok(c.execute(
        "DELETE FROM gateway_keys WHERE name=?1 AND ws=?2",
        params![name, ws],
    )? > 0)
}

/// A removed workspace takes its keys with it.
pub fn forget_ws(c: &Connection, ws: &str) -> rusqlite::Result<()> {
    c.execute("DELETE FROM gateway_keys WHERE ws=?1", [ws])
        .map(|_| ())
}

fn header_names(key: &Key, name: &str, blob: &[u8]) -> Vec<String> {
    crypto::open(key, &head_aad(name), blob)
        .and_then(|b| serde_json::from_slice::<Map<String, Value>>(&b).ok())
        .map(|m| m.keys().cloned().collect())
        .unwrap_or_default()
}

/// `GET /admin/api/gateways`: never a key, never a header value.
pub fn list(c: &Connection, key: &Key) -> rusqlite::Result<Value> {
    let rows: Vec<(String, String, String, String, Vec<u8>, i64)> = c
        .prepare("SELECT name,kind,url,models,headers,updated_at FROM gateways ORDER BY name")?
        .query_map([], |r| {
            Ok((
                r.get(0)?,
                r.get(1)?,
                r.get(2)?,
                r.get(3)?,
                r.get(4)?,
                r.get(5)?,
            ))
        })?
        .collect::<Result<_, _>>()?;
    let mut items = vec![];
    for (name, kind, url, models, head, at) in rows {
        let keys: Vec<Value> = c
            .prepare("SELECT ws,set_at FROM gateway_keys WHERE name=?1 ORDER BY ws")?
            .query_map([&name], |r| {
                Ok(json!({"ws": r.get::<_, String>(0)?, "set_at": r.get::<_, i64>(1)?}))
            })?
            .collect::<Result<_, _>>()?;
        items.push(
            json!({"name": name, "credential": format!("{PREFIX}{name}"), "kind": kind, "url": url,
            "models": serde_json::from_str::<Value>(&models).unwrap_or(json!({})),
            "headers": header_names(key, &name, &head), "updated_at": at, "keys": keys}),
        );
    }
    Ok(json!({"items": items, "kinds": KINDS}))
}

/// The `credentials` part of `me`'s refresh: `gateway-<name>` -> `{kind, url, token, models, headers}` for each
/// gateway with a key for `me` alone. A key or header blob that does not open is left out (never sent half).
pub fn for_ws(c: &Connection, key: &Key, me: &str) -> rusqlite::Result<Map<String, Value>> {
    let mut out = Map::new();
    let rows: Vec<GatewayRow> = c
        .prepare(
            "SELECT g.name,g.kind,g.url,g.models,g.headers,k.token FROM gateways g
             JOIN gateway_keys k ON k.name=g.name WHERE k.ws=?1 ORDER BY g.name",
        )?
        .query_map([me], |r| {
            Ok((
                r.get(0)?,
                r.get(1)?,
                r.get(2)?,
                r.get(3)?,
                r.get(4)?,
                r.get(5)?,
            ))
        })?
        .collect::<Result<_, _>>()?;
    for (name, kind, url, models, head, tok) in rows {
        let Some(token) =
            crypto::open(key, &key_aad(&name, me), &tok).and_then(|b| String::from_utf8(b).ok())
        else {
            continue;
        };
        let Some(headers) = crypto::open(key, &head_aad(&name), &head)
            .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
        else {
            continue;
        };
        let mut v = json!({"kind": kind, "url": url, "token": token,
            "models": serde_json::from_str::<Value>(&models).unwrap_or(json!({}))});
        if headers.as_object().is_some_and(|m| !m.is_empty()) {
            v["headers"] = headers;
        }
        out.insert(format!("{PREFIX}{name}"), v);
    }
    Ok(out)
}

/// The kind and address of one gateway (for the history line), None when there is none.
pub fn describe(c: &Connection, name: &str) -> rusqlite::Result<Option<(String, String)>> {
    c.query_row("SELECT kind,url FROM gateways WHERE name=?1", [name], |r| {
        Ok((r.get(0)?, r.get(1)?))
    })
    .optional()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn address_rules() {
        assert!(check_url("https://gateway.example.com/").is_ok());
        assert!(check_url("https://ai.nb.example.io/anthropic").is_ok());
        for bad in [
            "http://gateway.example.com",
            "https://127.0.0.1",
            "https://localhost:8443",
            "https://api.localhost",
            "https://10.0.0.4",
            "https://192.168.1.2",
            "https://169.254.169.254",
            "https://100.64.1.2",
            "https://[::1]",
            "https://[fe80::1]",
            "https://[fd00::1]",
            "https://user:pw@gateway.example.com",
            "https://gateway.example.com/?key=1",
            "https://gateway.example.com/#x",
            "https://intranet",
            "https://[::ffff:127.0.0.1]",
            "https://[::ffff:10.0.0.1]",
            "https://0.0.0.0",
            "https://[::]",
            "https://2130706433",
            "",
        ] {
            assert!(check_url(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn spec_rules() {
        let (k, u, m, h) = check_spec(&json!({"kind": "databricks", "url": "https://adb-1.azuredatabricks.net/ai-gateway/anthropic",
            "models": {"sonnet": "databricks-claude-sonnet-4"}})).unwrap();
        assert_eq!(
            (k.as_str(), u.as_str()),
            (
                "databricks",
                "https://adb-1.azuredatabricks.net/ai-gateway/anthropic"
            )
        );
        assert_eq!(m, json!({"sonnet": "databricks-claude-sonnet-4"}));
        assert_eq!(h["x-databricks-use-coding-agent-mode"], "true");
        // openai picks its own model
        assert!(check_spec(&json!({"kind": "openai", "url": "https://gw.example.com/v1"})).is_ok());
        assert!(
            check_spec(&json!({"kind": "anthropic", "url": "https://gw.example.com"})).is_err()
        );
        assert!(check_spec(
            &json!({"kind": "bedrock", "url": "https://gw.example.com", "models": {"opus": "x"}})
        )
        .is_err());
        for h in [
            "Authorization",
            "x-api-key",
            "API-Key",
            "Cookie",
            "Proxy-Authorization",
        ] {
            let r = check_spec(
                &json!({"url": "https://gw.example.com", "models": {"opus": "x"}, "headers": {h: "v"}}),
            );
            assert!(r.is_err(), "{h}");
        }
        assert!(
            check_spec(&json!({"url": "https://gw.example.com", "models": {"gpt": "x"}})).is_err()
        );
        assert!(check_spec(
            &json!({"url": "https://gw.example.com", "models": {"opus": "bad name"}})
        )
        .is_err());
    }

    #[test]
    fn names() {
        assert!(valid_name("mgmt"));
        assert!(valid_name(&"a".repeat(56)));
        assert!(!valid_name(&"a".repeat(57)));
        assert!(!valid_name("-x"));
        assert!(!valid_name("a/b"));
    }
}
