//! Shared config: skills, MCP servers, credentials, assigned per workspace.
use crate::crypto::{self, Key};
use crate::error::*;
use crate::store;
use base64::engine::general_purpose::STANDARD as B64;
use base64::Engine;
use rusqlite::{params, Connection};
use serde_json::{json, Map, Value};
use std::io::Read;
use std::path::Component;

pub const KINDS: [&str; 3] = ["skills", "mcp", "credentials"];
const MAX_UNPACKED: u64 = 20 * 1024 * 1024;

/// The transcription service for orch Companion in the workspaces the admin picks (ORCH-2903): a shared secret of
/// this reserved name whose value is `{url, token}`, never plain text. It rides the usual assign and refresh, so a
/// workspace that is no longer picked loses it on its next refresh.
pub const MEETING_SERVICE: &str = "orch-transcription";

/// The checked value for `MEETING_SERVICE`: the same address and key rules as the relay's own service.
pub fn meeting_service(v: &Value) -> Res<Value> {
    let url = v["url"].as_str().unwrap_or("").trim().trim_end_matches('/');
    let token = v["token"].as_str().unwrap_or("").trim();
    // only scheme, host and port: a path could carry a key, and the address is shown to the admin and the person
    let path = url.splitn(4, '/').nth(3).unwrap_or("");
    if !crate::transcribe::valid_service_url(url) || !path.is_empty() || url.contains("ort_") {
        return Err(invalid(
            "`value.url` must be the service address, such as http://transcription.example:8104.",
        ));
    }
    if !crate::transcribe::valid_service_token(token) {
        return Err(invalid(
            "`value.token` must be a service key (ort_ and 43 characters) from orch-transcription token add.",
        ));
    }
    Ok(json!({"url": url, "token": token}))
}

/// The address of `MEETING_SERVICE` for the admin page (never the key); null when none is saved or unreadable.
pub fn meeting_service_url(c: &Connection, key: &Key) -> Value {
    let blob: Option<Vec<u8>> = c
        .query_row(
            "SELECT value FROM creds WHERE name=?1",
            [MEETING_SERVICE],
            |r| r.get(0),
        )
        .ok();
    match blob.map(|b| dec(key, "credentials", MEETING_SERVICE, &b)) {
        Some(v) if v["url"].is_string() => json!({"url": v["url"]}),
        _ => Value::Null,
    }
}

pub fn aad(kind: &str, name: &str) -> String {
    match kind {
        "skills" => format!("skill:{name}"),
        "mcp" => format!("mcp:{name}"),
        "skillhead" => format!("skillhead:{name}"),
        _ => name.to_string(),
    }
}

pub fn valid_name(kind: &str, n: &str) -> bool {
    let ok = |c: char| c.is_ascii_alphanumeric() || c == '_' || c == '-' || c == '.';
    !n.is_empty() && n.len() <= 64 && n.chars().all(ok) && (kind != "skills" || !n.starts_with('.'))
}

/// Open one sealed item (null when it cannot be opened).
pub fn open_item(key: &Key, kind: &str, name: &str, blob: &[u8]) -> Value {
    dec(key, kind, name, blob)
}

fn dec(key: &Key, kind: &str, name: &str, blob: &[u8]) -> Value {
    try_dec(key, kind, name, blob).unwrap_or(Value::Null)
}

fn try_dec(key: &Key, kind: &str, name: &str, blob: &[u8]) -> Option<Value> {
    crypto::open(key, &aad(kind, name), blob).and_then(|b| serde_json::from_slice(&b).ok())
}

/// One item for a refresh. An item that cannot be opened is left out and named in the log, never sent as null
/// (ORCH-5033).
fn dec_to_send(key: &Key, kind: &str, name: &str, blob: &[u8], ws: &str) -> Option<Value> {
    let v = try_dec(key, kind, name, blob);
    if v.is_none() {
        tracing::warn!("shared {kind} item {name} cannot be opened, left out of the refresh of {ws}: save it again in the relay admin");
    }
    v
}

/// `GET /v1/refresh`: everything assigned to `me` plus the workspace directory.
pub fn snapshot(c: &Connection, key: &Key, me: &str) -> rusqlite::Result<Value> {
    let mut skills = vec![];
    for r in c
        .prepare("SELECT s.name,s.version,s.files,s.head FROM skills s JOIN assign a ON a.kind='skills' AND a.name=s.name WHERE a.ws=?1 ORDER BY s.name")?
        .query_map([me], |r| Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?, r.get::<_, Vec<u8>>(2)?, r.get::<_, Option<Vec<u8>>>(3)?)))?
    {
        let (n, v, f, h) = r?;
        let Some(files) = dec_to_send(key, "skills", &n, &f, me) else {
            continue;
        };
        // the header only repeats what the files say: without a readable one it is made from them
        let header = h
            .and_then(|h| try_dec(key, "skillhead", &n, &h))
            .unwrap_or_else(|| skill_header(&files));
        skills.push(json!({"name": n, "version": v, "shown_version": shown_version(&header, v),
            "header": header, "files": files}));
    }
    let mut mcp = Map::new();
    for r in c
        .prepare("SELECT m.name,m.config FROM mcp m JOIN assign a ON a.kind='mcp' AND a.name=m.name WHERE a.ws=?1")?
        .query_map([me], |r| Ok((r.get::<_, String>(0)?, r.get::<_, Vec<u8>>(1)?)))?
    {
        let (n, b) = r?;
        if let Some(v) = dec_to_send(key, "mcp", &n, &b, me) {
            mcp.insert(n, v);
        }
    }
    let mut creds = Map::new();
    for r in c
        .prepare("SELECT m.name,m.value FROM creds m JOIN assign a ON a.kind='credentials' AND a.name=m.name WHERE a.ws=?1")?
        .query_map([me], |r| Ok((r.get::<_, String>(0)?, r.get::<_, Vec<u8>>(1)?)))?
    {
        let (n, b) = r?;
        if let Some(v) = dec_to_send(key, "credentials", &n, &b, me) {
            creds.insert(n, v);
        }
    }
    // model gateways (ORCH-4377): only this workspace's own key, as `gateway-<name>`; none = not sent (revoked)
    creds.extend(crate::gateways::for_ws(c, key, me)?);
    Ok(
        json!({"version": store::version(c), "skills": skills, "mcp": mcp, "credentials": creds,
        "mcp_shared": crate::mcpshared::for_ws(c, me)?,
        "workspaces": store::directory(c, key, me)?, "serves": crate::feed::serves(c)?}),
    )
}

/// Unpack a skill `.tar.gz` into `{relative path: base64}`. A single top folder is stripped. Needs SKILL.md.
pub fn unpack_skill(data: &[u8]) -> Res<Value> {
    let gz = flate2::read::GzDecoder::new(data).take(MAX_UNPACKED + 1);
    let mut ar = tar::Archive::new(gz);
    let mut files: Vec<(Vec<String>, Vec<u8>)> = vec![];
    let mut total = 0u64;
    let entries = ar.entries().map_err(|_| invalid("Not a valid .tar.gz."))?;
    for e in entries {
        let mut e = e.map_err(|_| invalid("Not a valid .tar.gz."))?;
        if !e.header().entry_type().is_file() {
            continue;
        }
        let path = e
            .path()
            .map_err(|_| invalid("Bad path in archive."))?
            .into_owned();
        let mut parts = vec![];
        for c in path.components() {
            match c {
                Component::Normal(p) => parts.push(p.to_string_lossy().to_string()),
                Component::CurDir => {}
                _ => {
                    return Err(invalid(
                        "Archive paths must be relative and inside the folder.",
                    ))
                }
            }
        }
        if parts.is_empty() {
            continue;
        }
        let mut buf = vec![];
        e.read_to_end(&mut buf)
            .map_err(|_| invalid("Not a valid .tar.gz."))?;
        total += buf.len() as u64;
        if total > MAX_UNPACKED || files.len() > 500 {
            return Err(too_large("The skill is too big."));
        }
        files.push((parts, buf));
    }
    if !files.is_empty()
        && !files
            .iter()
            .any(|(p, _)| p.len() == 1 && p[0] == "SKILL.md")
        && files
            .iter()
            .all(|(p, _)| p.len() > 1 && p[0] == files[0].0[0])
    {
        for f in files.iter_mut() {
            f.0.remove(0);
        }
    }
    if !files
        .iter()
        .any(|(p, _)| p.len() == 1 && p[0] == "SKILL.md")
    {
        return Err(invalid("The skill folder needs a SKILL.md."));
    }
    let mut out = Map::new();
    for (p, b) in files {
        out.insert(p.join("/"), B64.encode(b).into());
    }
    Ok(Value::Object(out))
}

pub fn put_item(
    c: &Connection,
    key: &Key,
    kind: &str,
    name: &str,
    value: &Value,
) -> rusqlite::Result<i64> {
    let blob = crypto::seal(key, &aad(kind, name), &serde_json::to_vec(value).unwrap());
    let mut ver = 0;
    match kind {
        "skills" => {
            let head = crypto::seal(
                key,
                &aad("skillhead", name),
                &serde_json::to_vec(&skill_header(value)).unwrap(),
            );
            ver = c
                .query_row("SELECT version FROM skills WHERE name=?1", [name], |r| {
                    r.get::<_, i64>(0)
                })
                .unwrap_or(0)
                + 1;
            c.execute(
                "INSERT INTO skills(name,version,files,head) VALUES(?1,?2,?3,?4) ON CONFLICT(name) DO UPDATE SET version=?2, files=?3, head=?4",
                params![name, ver, blob, head],
            )?;
        }
        "mcp" => {
            c.execute(
                "INSERT INTO mcp(name,config) VALUES(?1,?2) ON CONFLICT(name) DO UPDATE SET config=?2",
                params![name, blob],
            )?;
        }
        _ => {
            c.execute(
                "INSERT INTO creds(name,value) VALUES(?1,?2) ON CONFLICT(name) DO UPDATE SET value=?2",
                params![name, blob],
            )?;
        }
    }
    Ok(ver)
}

pub fn table(kind: &str) -> &'static str {
    match kind {
        "skills" => "skills",
        "mcp" => "mcp",
        _ => "creds",
    }
}

/// The skills a stored skill names in `metadata.requires-skills` (skill format, ORCH-531 step 5): one comma line,
/// trimmed, empty parts dropped. A skill saved before the header column is read from its files. An unknown skill or
/// one without the field needs nothing.
pub fn requires_skills(c: &Connection, key: &Key, name: &str) -> Vec<String> {
    let row: Option<(Vec<u8>, Option<Vec<u8>>)> = c
        .query_row("SELECT files,head FROM skills WHERE name=?1", [name], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })
        .ok();
    let Some((f, h)) = row else { return vec![] };
    let header = match h {
        Some(h) => dec(key, "skillhead", name, &h),
        None => skill_header(&dec(key, "skills", name, &f)),
    };
    header["metadata"]["requires-skills"]
        .as_str()
        .unwrap_or("")
        .split(',')
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .collect()
}

pub fn assigned_ws(c: &Connection, kind: &str, name: &str) -> Vec<String> {
    c.prepare("SELECT ws FROM assign WHERE kind=?1 AND name=?2")
        .and_then(|mut s| s.query_map(params![kind, name], |r| r.get(0))?.collect())
        .unwrap_or_default()
}

// ---------- skill header (the frontmatter of SKILL.md) ----------
//
// A restricted reader for the flat skill header (skill format, ORCH-531): top-level `key: value` lines and one
// `metadata:` map of text values. Anything fancier (nested maps, lists, anchors) is skipped, never an error:
// the header only feeds labels and the platform check, the files stay as the admin uploaded them.

const HEAD_MAX: usize = 16 * 1024;
const VALUE_MAX: usize = 1024;
const META_MAX: usize = 64;

/// The version people see: `metadata.version` when the skill sets one, else the relay's own counter.
pub fn shown_version(header: &Value, counter: i64) -> String {
    match header["metadata"]["version"].as_str() {
        Some(v) if !v.is_empty() => v.to_string(),
        _ => counter.to_string(),
    }
}

fn head_key_ok(k: &str) -> bool {
    !k.is_empty()
        && k.len() <= 64
        && k.chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.'))
}

/// True when the text after a key's colon holds no value (empty or only a comment): a map follows.
fn head_empty(raw: &str) -> bool {
    let v = raw.trim();
    v.is_empty() || v.starts_with('#')
}

/// One quoted value: the text inside the quotes, when what follows the closing quote is empty or a comment.
fn head_quoted(v: &str, q: char) -> Option<String> {
    let mut out = String::new();
    let mut it = v[1..].char_indices().peekable();
    while let Some((i, c)) = it.next() {
        if q == '"' && c == '\\' {
            match it.next() {
                Some((_, '"')) => out.push('"'),
                Some((_, '\\')) => out.push('\\'),
                Some((_, o)) => {
                    out.push('\\');
                    out.push(o);
                }
                None => return None,
            }
        } else if c == q {
            if q == '\'' && it.peek().map(|p| p.1) == Some('\'') {
                it.next();
                out.push('\'');
                continue;
            }
            return head_empty(&v[1 + i + 1..]).then_some(out);
        } else {
            out.push(c);
        }
    }
    None
}

fn head_value(raw: &str) -> Option<String> {
    let v = raw.trim();
    let out = if v.starts_with(['"', '\'']) {
        head_quoted(v, v.chars().next()?)?
    } else {
        if v.starts_with(['[', '{', '&', '*', '!', '|', '>']) {
            return None;
        }
        match v.find(" #").or_else(|| v.find("\t#")) {
            Some(i) => v[..i].trim_end().to_string(),
            None => v.to_string(),
        }
    };
    let out: String = out.chars().filter(|c| !c.is_control()).collect();
    (out.chars().count() <= VALUE_MAX).then_some(out)
}

/// The parsed header of a skill's `SKILL.md` (files as `{path: base64}`): `{"name", "description",
/// "metadata": {key: text}}`, only what was readable. `{}` when there is no header.
pub fn skill_header(files: &Value) -> Value {
    let text = files["SKILL.md"]
        .as_str()
        .and_then(|b| B64.decode(b).ok())
        .and_then(|b| String::from_utf8(b).ok())
        .unwrap_or_default();
    let mut lines = text.lines();
    if lines.next().map(str::trim_end) != Some("---") {
        return json!({});
    }
    let mut out = Map::new();
    let mut meta = Map::new();
    let mut in_meta = false;
    let mut meta_indent = 0;
    let mut size = 0;
    for line in lines {
        size += line.len() + 1;
        if size > HEAD_MAX || line.trim_end() == "---" {
            break;
        }
        if line.trim().is_empty() || line.trim_start().starts_with('#') {
            continue;
        }
        let indent = line.len() - line.trim_start().len();
        let Some((k, v)) = line.trim().split_once(':') else {
            continue;
        };
        let k = k.trim();
        if indent == 0 {
            in_meta = k == "metadata" && head_empty(v);
            meta_indent = 0;
            if !in_meta && matches!(k, "name" | "description") {
                if let Some(v) = head_value(v) {
                    out.insert(k.to_string(), v.into());
                }
            }
        } else if in_meta {
            // only the first level of metadata (its indent is set by the first line, readable key or not):
            // a deeper line belongs to a nested map, which is skipped
            if meta_indent == 0 {
                meta_indent = indent;
            }
            if indent != meta_indent || head_empty(v) || !head_key_ok(k) || meta.len() >= META_MAX {
                continue;
            }
            if let Some(v) = head_value(v) {
                meta.insert(k.to_string(), v.into());
            }
        }
    }
    if !meta.is_empty() {
        out.insert("metadata".into(), Value::Object(meta));
    }
    Value::Object(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn head(text: &str) -> Value {
        skill_header(&json!({"SKILL.md": B64.encode(text)}))
    }

    #[test]
    fn reads_the_flat_header() {
        let h = head(
            "---\nname: github\ndescription: \"GitHub work. Use when a PR: \\\"x\\\"\"\nlicense: MIT\n\
             metadata:\n  version: \"1.2.0\"\n  owner: Severin # who\n  status: 'draft'\n  platforms: \"macos, windows\"\n\
             ---\nbody: not header\n",
        );
        assert_eq!(h["name"], "github");
        assert_eq!(h["description"], "GitHub work. Use when a PR: \"x\"");
        assert_eq!(
            h["metadata"],
            json!({"version": "1.2.0", "owner": "Severin", "status": "draft", "platforms": "macos, windows"})
        );
        assert!(h.get("license").is_none() && h.get("body").is_none());
        assert_eq!(shown_version(&h, 7), "1.2.0");
    }

    #[test]
    fn skips_what_it_cannot_read() {
        assert_eq!(head("no header\nname: x\n"), json!({}));
        assert_eq!(skill_header(&json!({})), json!({}));
        assert_eq!(skill_header(&Value::Null), json!({}));
        let h = head(
            "---\nname: x\nmetadata:\n  nested:\n    deep: a\n  list: [a, b]\n  bad key!: v\n  ok: \"v\"\n\
             status: draft\n---\n",
        );
        // nested and list values, bad keys and top-level extras are left out; metadata ends at the next top-level key
        assert_eq!(h, json!({"name": "x", "metadata": {"ok": "v"}}));
        assert_eq!(shown_version(&h, 3), "3");
        let h = head(
            "---\nname: \"x\" # the name\nmetadata: # what it needs\n  bad key!:\n    platforms: windows\n  platforms: 'linux' \
             # only here\n  owner: \"A \\\"B\\\"\" # quoted\n  note: it's a#tag\n  odd: \"open\n---\n",
        );
        // comments after a value or a map key are dropped; a nested line under a skipped key stays out
        assert_eq!(
            h,
            json!({"name": "x", "metadata": {"platforms": "linux", "owner": "A \"B\"", "note": "it's a#tag"}})
        );
        let long = format!("---\nmetadata:\n  owner: {}\n---\n", "a".repeat(2000));
        assert_eq!(head(&long), json!({}));
    }
}
