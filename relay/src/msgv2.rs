//! The message standard (contracts/message-standard.md, `orch.msg/2`): one envelope for workspace to workspace,
//! workspace to phone and webhooks, with one permission per action.
//!
//! The `ms_*` functions follow the contract's model in `contracts/validate.py` (kind `message-standard`) one to one,
//! so `tests/message_standard_vectors.rs` replays `contracts/vectors/message-standard-v1.json` against them. The
//! relay builds the context of each check from its own records (pair rules, phone lists, webhook actions, stored
//! messages); grants and decisions live in the receiving workspace, which runs the same functions again.
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::sync::OnceLock;
use unicode_normalization::UnicodeNormalization;

pub const SCHEMA_V2: &str = "orch.msg/2";
/// Values that decide a request or command (§6.2).
pub const SETTLED: [&str; 5] = ["answered", "allowed", "refused", "expired", "taken_back"];
pub const COMMANDS: [&str; 4] = ["open_chat", "make_ticket", "start_ticket", "stop_ticket"];

static SCHEMA: OnceLock<jsonschema::JSONSchema> = OnceLock::new();

/// message-v2.schema.json refers to message.schema.json for a few shared shapes. The relay compiles one document:
/// the v1 `$defs` are copied in under `v1__<name>` and every reference to them is pointed there.
fn schema() -> &'static jsonschema::JSONSchema {
    SCHEMA.get_or_init(|| {
        let mut v2: Value =
            serde_json::from_str(include_str!("../../contracts/message-v2.schema.json"))
                .expect("message v2 schema");
        let v1: Value = serde_json::from_str(include_str!("../../contracts/message.schema.json"))
            .expect("message schema");
        fn rewrite(v: &mut Value, from: &str, to: &str) {
            match v {
                Value::Object(o) => {
                    if let Some(Value::String(r)) = o.get_mut("$ref") {
                        if let Some(rest) = r.strip_prefix(from) {
                            *r = format!("{to}{rest}");
                        }
                    }
                    o.values_mut().for_each(|x| rewrite(x, from, to));
                }
                Value::Array(a) => a.iter_mut().for_each(|x| rewrite(x, from, to)),
                _ => {}
            }
        }
        rewrite(&mut v2, "message.schema.json#/$defs/", "#/$defs/v1__");
        let defs = v2["$defs"].as_object_mut().expect("v2 $defs");
        for (k, d) in v1["$defs"].as_object().expect("v1 $defs") {
            let mut d = d.clone();
            rewrite(&mut d, "#/$defs/", "#/$defs/v1__");
            defs.insert(format!("v1__{k}"), d);
        }
        if let Some(o) = v2.as_object_mut() {
            o.remove("$id");
        }
        jsonschema::JSONSchema::options()
            .should_validate_formats(true)
            .compile(&v2)
            .expect("compile message v2 schema")
    })
}

/// Err(text of the first problems) when `msg` is not a valid orch.msg/2 shape.
pub fn validate_schema(msg: &Value) -> Result<(), String> {
    match schema().validate(msg) {
        Ok(()) => Ok(()),
        Err(errs) => Err(errs
            .take(3)
            .map(|e| format!("{} ({})", e, e.instance_path))
            .collect::<Vec<_>>()
            .join("; ")),
    }
}

fn s<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(Value::as_str).unwrap_or("")
}

fn has(v: &Value, k: &str) -> bool {
    v.get(k).is_some_and(|x| !x.is_null())
}

/// Characters a summary may not hold (§4.1): controls (but the line break), zero-width and bidi marks.
fn is_ctrl(c: char) -> bool {
    matches!(c as u32,
        0x00..=0x09 | 0x0b..=0x1f | 0x7f..=0x9f | 0x200b..=0x200f | 0x2028 | 0x2029 | 0x202a..=0x202e
        | 0x2066..=0x2069 | 0xfeff)
}

fn is_ctrl_any(c: char) -> bool {
    c == '\n' || is_ctrl(c)
}

/// Python `str.splitlines()` line ends.
fn is_line_end(c: char) -> bool {
    matches!(
        c,
        '\n' | '\r'
            | '\x0b'
            | '\x0c'
            | '\x1c'
            | '\x1d'
            | '\x1e'
            | '\u{85}'
            | '\u{2028}'
            | '\u{2029}'
    )
}

fn split_lines(t: &str) -> Vec<&str> {
    // "\r\n" is one line end, as in Python
    let mut out = Vec::new();
    let mut start = 0;
    let b: Vec<(usize, char)> = t.char_indices().collect();
    let mut i = 0;
    while i < b.len() {
        let (pos, c) = b[i];
        if is_line_end(c) {
            out.push(&t[start..pos]);
            let mut next = pos + c.len_utf8();
            if c == '\r' && i + 1 < b.len() && b[i + 1].1 == '\n' {
                next += 1;
                i += 1;
            }
            start = next;
        }
        i += 1;
    }
    if start < t.len() {
        out.push(&t[start..]);
    }
    out
}

fn nfc(t: &str) -> String {
    t.nfc().collect()
}

fn take_chars(t: &str, n: usize) -> String {
    t.chars().take(n).collect()
}

/// §4.1: required, 1..200 code points after NFC, at most one line break, no table row or code fence, no control or
/// bidi characters. Returns `ok` or the reason.
pub fn ms_summary(text: Option<&str>) -> &'static str {
    let Some(text) = text.filter(|t| !t.trim().is_empty()) else {
        return "empty";
    };
    let t = nfc(text);
    if t.chars().count() > 200 {
        return "too_long";
    }
    if t.matches('\n').count() > 1 {
        return "too_many_lines";
    }
    let table_row = t.split('\n').any(|ln| {
        let l = ln.trim();
        l.len() >= 2 && l.starts_with('|') && l.ends_with('|')
    });
    if t.contains("```") || table_row {
        return "table_or_code";
    }
    if t.chars().any(is_ctrl) {
        return "control_char";
    }
    "ok"
}

/// The person-facing words for a summary that breaks the rule (repairable, §4.1).
pub fn summary_error(text: Option<&str>) -> Option<String> {
    let n = text.map(|t| nfc(t).chars().count()).unwrap_or(0);
    match ms_summary(text) {
        "ok" => None,
        "empty" => Some("A summary is needed: one short line (at most 200 characters).".into()),
        "too_long" => Some(format!(
            "Summary is {n} characters; at most 200. Move the rest to details."
        )),
        "too_many_lines" => {
            Some("Summary has more than two lines. Move the rest to details.".into())
        }
        "table_or_code" => Some("Summary has a table or code. Move it to details.".into()),
        _ => Some("Summary has control or hidden characters. Remove them.".into()),
    }
}

fn compact(v: &Value) -> String {
    serde_json::to_string(v).unwrap_or_default()
}

/// §3.6: byte caps, counted as compact UTF-8.
pub fn ms_limits(m: &Value) -> &'static str {
    if s(m, "details").len() > 65536 {
        return "details_too_big";
    }
    if let Some(tv) = m.get("state").and_then(|st| st.get("ticket_view")) {
        if compact(tv).len() > 16384 {
            return "ticket_view_too_big";
        }
    }
    "ok"
}

/// §4.3: an older message without summary: its first non-empty line, cut at 199 code points plus an ellipsis.
pub fn ms_fallback_summary(text: &str) -> String {
    let t = nfc(text);
    let line = split_lines(&t)
        .into_iter()
        .map(str::trim)
        .find(|l| !l.is_empty())
        .unwrap_or("");
    let line: String = line.chars().filter(|c| !is_ctrl_any(*c)).collect();
    let line = line
        .trim_start_matches(['#', '>', '*', '-', ' '])
        .trim()
        .to_string();
    if line.is_empty() {
        return "(no text)".into();
    }
    if line.chars().count() <= 200 {
        line
    } else {
        format!("{}…", take_chars(&line, 199))
    }
}

/// §4.3: Details of an older message = its text without the line that became the summary (no repeat).
pub fn ms_rest(text: &str, summary: &str) -> String {
    let t = text.trim();
    let first = split_lines(t)
        .into_iter()
        .find(|l| !l.trim().is_empty())
        .unwrap_or("");
    if !first.is_empty() && ms_fallback_summary(first) == summary && !summary.ends_with('…') {
        if let Some(i) = t.find(first) {
            return t[i + first.len()..].trim().to_string();
        }
    }
    t.to_string()
}

/// Canonical JSON: keys sorted, no spaces, non-ASCII kept (Python `json.dumps(sort_keys=True,
/// separators=(",", ":"), ensure_ascii=False)`).
pub fn canonical(v: &Value) -> String {
    fn sorted(v: &Value) -> Value {
        match v {
            Value::Object(o) => {
                let mut keys: Vec<&String> = o.keys().collect();
                keys.sort();
                let mut m = Map::new();
                for k in keys {
                    m.insert(k.clone(), sorted(&o[k]));
                }
                Value::Object(m)
            }
            Value::Array(a) => Value::Array(a.iter().map(sorted).collect()),
            x => x.clone(),
        }
    }
    // serde_json's Map keeps insertion order only with `preserve_order`; build the text by hand to be sure.
    fn write(v: &Value, out: &mut String) {
        match v {
            Value::Object(o) => {
                let mut keys: Vec<&String> = o.keys().collect();
                keys.sort();
                out.push('{');
                for (i, k) in keys.into_iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    out.push_str(&serde_json::to_string(k).unwrap());
                    out.push(':');
                    write(&o[k], out);
                }
                out.push('}');
            }
            Value::Array(a) => {
                out.push('[');
                for (i, x) in a.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    write(x, out);
                }
                out.push(']');
            }
            x => out.push_str(&serde_json::to_string(x).unwrap()),
        }
    }
    let mut out = String::new();
    write(&sorted(v), &mut out);
    out
}

/// §5.3: SHA-256 of the canonical JSON of `{subtype, target, chat, title, task, ticket, members, limits, run}`.
pub fn ms_params_sha(m: &Value) -> String {
    let c = &m["command"];
    let mut p = Map::new();
    p.insert("subtype".into(), m["subtype"].clone());
    p.insert("target".into(), c["target"].clone());
    p.insert("chat".into(), m["chat"].clone());
    for k in ["title", "task", "ticket", "members", "limits", "run"] {
        if let Some(x) = c.get(k) {
            p.insert(k.into(), x.clone());
        }
    }
    hex::encode(Sha256::digest(canonical(&Value::Object(p)).as_bytes()))
}

/// §5.1: the permissions a message needs, every one checked on its own; attachments need files on every kind.
pub fn ms_actions(m: &Value) -> Vec<&'static str> {
    let mut acts: Vec<&'static str> = Vec::new();
    match s(m, "kind") {
        "command" => {
            let st = s(m, "subtype");
            acts.push(
                COMMANDS
                    .iter()
                    .find(|c| **c == st)
                    .copied()
                    .unwrap_or("unknown"),
            );
        }
        "request" => acts.push("request"),
        _ => acts.push("message"),
    }
    let files = m["attachments"]
        .as_array()
        .is_some_and(|a| a.iter().any(|x| s(x, "kind") != "link"));
    if files {
        acts.push("files");
    }
    acts
}

/// The pair rule each action needs at the relay (§5.1).
pub fn pair_rule(action: &str) -> &'static str {
    match action {
        "files" => "files",
        "open_chat" => "talk",
        "make_ticket" => "delegate",
        "start_ticket" => "start",
        _ => "text",
    }
}

/// §4.5: every file an option shows must be one of the message's own attachments.
pub fn ms_file_refs_ok(m: &Value) -> bool {
    let ids: Vec<&str> = m["attachments"]
        .as_array()
        .map(|a| a.iter().filter_map(|x| x["id"].as_str()).collect())
        .unwrap_or_default();
    m["request"]["options"]
        .as_array()
        .map(|opts| {
            opts.iter()
                .filter_map(|o| o.get("file"))
                .all(|f| f.as_str().is_some_and(|f| ids.contains(&f)))
        })
        .unwrap_or(true)
}

pub fn ms_grant_live(g: &Value, now: &str) -> bool {
    !has(g, "taken_back_at") && (!has(g, "expires_at") || s(g, "expires_at") > now)
}

/// §5.5: does the grant's scope cover this command? Only hashed fields count; an unknown scope never matches.
pub fn ms_grant_covers(g: &Value, m: &Value) -> bool {
    let sc = &g["scope"];
    match s(sc, "of") {
        "chat" => has(sc, "chat") && sc["chat"] == m["chat"],
        "ticket" => {
            let t = &m["command"]["ticket"];
            has(t, "owner")
                && t["owner"] == g["receiver"]
                && has(sc, "ticket")
                && sc["ticket"] == t["id"]
        }
        "workspace" => true,
        _ => false,
    }
}

pub fn ms_grant_fits(g: &Value, sender: &str, m: &Value, now: &str) -> bool {
    ms_grant_live(g, now)
        && s(g, "sender") == sender
        && g["receiver"] == m["command"]["target"]
        && g["action"] == m["subtype"]
        && ms_grant_covers(g, m)
}

fn list_has(v: &Value, x: &str) -> bool {
    v.as_array()
        .is_some_and(|a| a.iter().any(|y| y.as_str() == Some(x)))
}

/// What kind of sender an address is: `ws`, `ph`, `webhook` or anything else (refused for chat items).
pub fn sender_kind(sender: &str) -> &str {
    if sender.starts_with("webhook:") {
        "webhook"
    } else {
        sender.split('_').next().unwrap_or("")
    }
}

/// §5: relay check (sender = sign-in, pair rule per action, membership, file references), then the receiver's check.
/// Context fields as in the vectors: `message`, `signed_in`, `now`, `pair` (`"from>to": [rules]`), `phone_list`,
/// `webhook_actions`, `members`, `grants`, `phone_rights` and, for state, the fields of [`ms_state_writer`].
/// Answers `deliver`, `run`, `ask_person` or a `refused_*` reason.
pub fn ms_authorize(c: &Value) -> String {
    let m = &c["message"];
    let now = s(c, "now");
    let sender = s(c, "signed_in");
    if s(m, "from") != sender || m.get("via").is_some() {
        return "refused_sender".into();
    }
    let acts = ms_actions(m);
    if acts.contains(&"unknown") {
        return "refused_unknown_action".into();
    }
    if !ms_file_refs_ok(m) {
        return "refused_file_ref".into();
    }
    if has(m, "chat") && has(c, "members") && !list_has(&c["members"], sender) {
        return "refused_not_member".into();
    }
    let kind = sender_kind(sender);
    let to = s(m, "to");
    if acts.contains(&"stop_ticket") && kind != "ph" {
        return "refused_pair".into(); // only a person's own device stops a helper (ORCH-5928)
    }
    for a in &acts {
        match kind {
            "ws" => {
                let rules = &c["pair"][format!("{sender}>{to}")];
                if !list_has(rules, pair_rule(a)) {
                    return "refused_pair".into();
                }
            }
            "ph" => {
                if !list_has(&c["phone_list"], to) {
                    return "refused_pair".into();
                }
            }
            "webhook" => {
                let ok = match c.get("webhook_actions") {
                    Some(l) if !l.is_null() => list_has(l, a),
                    _ => *a == "message",
                };
                if !ok {
                    return "refused_pair".into();
                }
            }
            _ => return "refused_sender".into(),
        }
    }
    if s(m, "kind") == "state" {
        return if ms_state_writer(c) == "ok" {
            "deliver".into()
        } else {
            "refused_state_writer".into()
        };
    }
    if s(m, "kind") != "command" {
        return "deliver".into();
    }
    let cmd = &m["command"];
    if s(cmd, "target") != to {
        return "refused_target".into();
    }
    if s(cmd, "params_sha256") != ms_params_sha(m) {
        return "refused_params".into();
    }
    if has(cmd, "expires_at") && s(cmd, "expires_at") <= now {
        return "refused_expired".into();
    }
    if s(m, "subtype") == "stop_ticket" {
        // never a card, never an Always: who may start work there may stop it. The relay does not know who may
        // (`may_start` absent): the workspace decides.
        return if c["may_start"] == json!(false) {
            "refused_right".into()
        } else {
            "run".into()
        };
    }
    let fits = |list: &Value| {
        list.as_array()
            .is_some_and(|a| a.iter().any(|g| ms_grant_fits(g, sender, m, now)))
    };
    if fits(&c["grants"]) {
        return "run".into();
    }
    match kind {
        "ws" => "ask_person".into(),
        "ph" => {
            if fits(&c["phone_rights"]) {
                "run".into()
            } else {
                "ask_person".into()
            }
        }
        _ => "refused_pair".into(),
    }
}

/// §6.5: who may write which state. The item's owner (the requester of a request, the target of a command) for
/// item; the person themself for read; the receiving workspace for grant; the ticket's owner for ticket.
pub fn ms_state_writer(c: &Value) -> &'static str {
    let m = &c["message"];
    let who = s(c, "signed_in");
    let st = &m["state"];
    match s(m, "subtype") {
        "item" => {
            let of = s(st, "of");
            let it = &c["items"][of];
            if !it.is_object() {
                return "unknown_item";
            }
            let owner = if s(it, "kind") == "command" {
                s(it, "target")
            } else {
                s(it, "from")
            };
            if who != owner {
                return "not_owner";
            }
            let v = s(st, "value");
            if s(it, "kind") == "command"
                && (v == "allowed" || v == "refused")
                && s(&c["decided"], of) != v
            {
                return "no_decision";
            }
            "ok"
        }
        "read" => {
            if !has(c, "signed_in_person") || st["reader"] != c["signed_in_person"] {
                return "not_reader";
            }
            let up = st["read_up_to"].as_i64().unwrap_or(i64::MAX);
            if up <= c["last_seq"].as_i64().unwrap_or(0) {
                "ok"
            } else {
                "beyond_last"
            }
        }
        "grant" => {
            let g = &st["grant"];
            if who != s(g, "receiver") {
                return "not_receiver";
            }
            let gid = s(g, "id");
            if has(g, "taken_back_at") {
                let tb = &c["take_backs"][gid];
                let ok = list_has(&c["grants_on_record"], gid)
                    && tb.is_object()
                    && tb["by"] == g["taken_back_by"]
                    && list_has(&c["deciders"], s(tb, "by"));
                return if ok { "ok" } else { "no_decision" };
            }
            let d = &c["decisions"][gid];
            if d.is_object() && s(d, "choice") == "always" && d["by"] == g["created_by"] {
                "ok"
            } else {
                "no_decision"
            }
        }
        "ticket" => {
            let tid = s(&m["ticket"], "id");
            let known = &c["tickets"][tid];
            if !known.is_object() {
                return "unknown_ticket";
            }
            if s(known, "owner") == who && who == s(&m["ticket"], "owner") {
                "ok"
            } else {
                "not_owner"
            }
        }
        // the workspace a phone asked answers about its own tickets (ORCH-5923)
        "found" => {
            if crate::fanout::is_ws(who) && who == s(m, "from") {
                "ok"
            } else {
                "not_owner"
            }
        }
        _ => "unknown_subtype",
    }
}

/// §5.3-5.5: a decision resolves exactly one pending command; only a person who may decide at the target, logged
/// in as themself; Always is a grant whose scope covers the command.
pub fn ms_decide(c: &Value) -> &'static str {
    let cmd = &c["command"];
    let d = &c["decision"];
    let st = c.get("state").and_then(Value::as_str).unwrap_or("open");
    let by = s(&d["decision"], "by");
    if !by.starts_with("human:") || by != s(c, "signed_in_person") || !list_has(&c["deciders"], by)
    {
        return "refused_not_person";
    }
    if s(d, "reply_to") != s(cmd, "id") {
        return "refused_wrong_command";
    }
    if SETTLED.contains(&st) || ["started", "finished", "failed"].contains(&st) {
        return "refused_resolved";
    }
    let cc = &cmd["command"];
    if has(cc, "expires_at") && s(cc, "expires_at") <= s(c, "now") {
        return "refused_expired";
    }
    if s(&d["decision"], "params_sha256") != s(cc, "params_sha256")
        || s(cc, "params_sha256") != ms_params_sha(cmd)
    {
        return "refused_params";
    }
    match s(&d["decision"], "choice") {
        "no" => "refused",
        "always" => {
            let g = &d["decision"]["grant"];
            let ok = g.is_object()
                && g["sender"] == cmd["from"]
                && g["receiver"] == cc["target"]
                && g["action"] == cmd["subtype"]
                && s(g, "created_by") == by
                && ms_grant_live(g, s(c, "now"))
                && ms_grant_covers(g, cmd);
            if ok {
                "allowed"
            } else {
                "refused_grant_scope"
            }
        }
        _ => "allowed",
    }
}

/// §6.2: an answer counts only from a listed respondent signed in as themself, with an option of that request (or
/// own words where free_text), while the request is open and not expired; a phone answer needs its client_id.
pub fn ms_answer(c: &Value) -> &'static str {
    let r = &c["request"];
    let a = &c["answer"];
    let st = c.get("state").and_then(Value::as_str).unwrap_or("open");
    let by = s(&a["answer"], "by");
    let resp: Vec<&str> = r["request"]["respondents"]
        .as_array()
        .map(|l| {
            l.iter()
                .filter_map(Value::as_str)
                .map(|x| {
                    if x == "human:owner" {
                        s(c, "owner_person")
                    } else {
                        x
                    }
                })
                .collect()
        })
        .unwrap_or_default();
    let actor = if has(c, "signed_in_person") {
        s(c, "signed_in_person")
    } else {
        s(c, "signed_in")
    };
    if by.is_empty() || !resp.contains(&by) || by != actor {
        return "refused_not_respondent";
    }
    if s(a, "reply_to") != s(r, "id") {
        return "refused_wrong_request";
    }
    if SETTLED.contains(&st) {
        return "refused_resolved";
    }
    let rq = &r["request"];
    if has(rq, "expires_at") && s(rq, "expires_at") <= s(c, "now") {
        return "refused_expired";
    }
    let opt = s(&a["answer"], "option");
    if opt == "other" {
        if rq["free_text"] != true || s(&a["answer"], "text").is_empty() {
            return "refused_option";
        }
    } else if !rq["options"]
        .as_array()
        .is_some_and(|o| o.iter().any(|x| s(x, "id") == opt))
    {
        return "refused_option";
    }
    if s(&a["via"], "by") == "phone" && !has(&a["answer"], "client_id") {
        return "refused_no_client_id";
    }
    "answered"
}

fn next_values(v: &str) -> &'static [&'static str] {
    match v {
        "open" => &[
            "read",
            "answered",
            "allowed",
            "refused",
            "expired",
            "taken_back",
        ],
        "read" => &["answered", "allowed", "refused", "expired", "taken_back"],
        "allowed" => &["started", "expired", "taken_back"],
        "started" => &["finished", "failed"],
        _ => &[],
    }
}

pub fn where_words(w: &str) -> &'static str {
    match w {
        "workspace" => "in the workspace",
        "phone" => "on the phone",
        "other_workspace" => "in another workspace",
        "orch" => "by orch",
        _ => "elsewhere",
    }
}

/// §6.2: fold the state events of one item in the owner's `rev` order. Values only move forward; a missing rev =
/// `gap`. Returns `{value, where, ignored, gap, label}`.
pub fn ms_fold(events: &[Value]) -> Value {
    let mut evs: Vec<&Value> = events.iter().collect();
    evs.sort_by_key(|e| e["rev"].as_i64().unwrap_or(0));
    let revs: Vec<i64> = evs.iter().filter_map(|e| e["rev"].as_i64()).collect();
    let gap = !revs.is_empty()
        && revs
            .iter()
            .enumerate()
            .any(|(i, r)| *r != revs[0] + i as i64);
    let (mut value, mut wh, mut ignored) = ("open".to_string(), Value::Null, 0);
    for e in evs {
        let v = s(e, "value");
        if next_values(&value).contains(&v) {
            value = v.to_string();
            wh = e.get("where").cloned().unwrap_or(Value::Null);
        } else {
            ignored += 1;
        }
    }
    let word = match value.as_str() {
        "answered" => "Answered",
        "allowed" => "Allowed",
        "refused" => "Not allowed",
        "expired" | "taken_back" => "No longer needed",
        "finished" => "Finished",
        "failed" => "Failed",
        "started" => "Started",
        "open" => "Open",
        _ => "Read",
    };
    let mut label = word.to_string();
    if ["answered", "allowed", "refused"].contains(&value.as_str()) {
        if let Some(w) = wh.as_str() {
            label = format!("{label} {}", where_words(w));
        }
    }
    json!({"value": value, "where": wh, "ignored": ignored, "gap": gap, "label": label})
}

/// §6.3: read marks per reader only grow and never pass the chat's last seq; the highest wins in any order.
pub fn ms_read(marks: &[Value], last_seq: i64) -> Map<String, Value> {
    let mut out = Map::new();
    for mk in marks {
        let r = s(mk, "reader").to_string();
        let cur = out.get(&r).and_then(Value::as_i64).unwrap_or(0);
        let up = mk["read_up_to"].as_i64().unwrap_or(0);
        out.insert(r, last_seq.min(cur.max(up)).into());
    }
    out
}

/// §6.4: one execution record per (sender, command id). Some(number of runs), or None on a conflict.
pub fn ms_runs(deliveries: &[Value]) -> Option<usize> {
    let mut seen: std::collections::HashMap<(String, String), String> = Default::default();
    for d in deliveries {
        let k = (s(d, "from").to_string(), s(d, "id").to_string());
        let sha = s(d, "params_sha256").to_string();
        match seen.get(&k) {
            Some(p) if *p != sha => return None,
            Some(_) => {}
            None => {
                seen.insert(k, sha);
            }
        }
    }
    Some(seen.len())
}

/// §3.5: what the receiving workspace does with an arriving message.
pub fn ms_route(c: &Value) -> &'static str {
    let m = &c["message"];
    let me = s(c, "me");
    match s(m, "kind") {
        "state" => return "state",
        "command" => {
            return if s(m, "subtype") == "make_ticket" {
                "new_request"
            } else {
                "command"
            }
        }
        _ => {}
    }
    let open_t = &c["open_tickets"];
    let conn = &c["connected"];
    let from = s(m, "from");
    let t = &m["ticket"];
    if t.is_object() && s(t, "owner") == me && list_has(open_t, s(t, "id")) {
        return if list_has(&conn[s(t, "id")], from) {
            "connected_ticket"
        } else {
            "new_request"
        };
    }
    let rt = s(&c["sent_by_ticket"], s(m, "reply_to"));
    if !rt.is_empty() {
        return if list_has(open_t, rt) && list_has(&conn[rt], from) {
            "connected_ticket"
        } else {
            "chat"
        };
    }
    "chat"
}

/// §7.3: translate one v2 message for a receiver that reads only orch.msg/1. None = not sendable to it.
pub fn ms_down(m: &Value) -> Option<Value> {
    let mut base = json!({"schema": "orch.msg/1", "id": m["id"], "from": m["from"], "to": m["to"],
        "created_at": m["created_at"]});
    if m["ticket"].is_object() {
        base["ticket"] = m["ticket"]["id"].clone();
        if has(&m["ticket"], "key") {
            base["key"] = m["ticket"]["key"].clone();
        }
    }
    if !s(m, "reply_to").is_empty() {
        base["reply_to"] = m["reply_to"].clone();
    }
    let (k, st) = (s(m, "kind"), s(m, "subtype"));
    let mut text = s(m, "summary").to_string();
    if !s(m, "details").is_empty() {
        text = take_chars(&format!("{text}\n\n{}", s(m, "details")), 20000);
    }
    let lines: Vec<String> = m["attachments"]
        .as_array()
        .map(|a| {
            a.iter()
                .map(|x| {
                    if s(x, "kind") == "link" {
                        format!("Link: {} {}", s(x, "name"), s(x, "url"))
                    } else {
                        format!("Attachment: {}", s(x, "name"))
                    }
                })
                .collect()
        })
        .unwrap_or_default();
    if !lines.is_empty() {
        text = take_chars(&format!("{text}\n\n{}", lines.join("\n")), 20000);
    }
    let with = |mut b: Value, typ: &str, body: Value| {
        b["type"] = typ.into();
        b["body"] = body;
        Some(b)
    };
    match (k, st) {
        ("message", "note" | "result" | "digest" | "update" | "receipt" | "file") => {
            let mut body = json!({"text": text});
            match st {
                "update" => body["update"] = m["body"]["update"].clone(),
                "result" => body["update"] = json!({"kind": "result"}),
                "digest" => body["update"] = json!({"kind": "note"}),
                "receipt" => body["update"] = json!({"kind": "ack"}),
                _ => {}
            }
            with(base, "text", body)
        }
        ("request", "question" | "pick" | "review") => {
            let r = &m["request"];
            let opts = r["options"].as_array().cloned().unwrap_or_default();
            let labels: Vec<&str> = opts.iter().map(|o| s(o, "label")).collect();
            let mut uniq = labels.clone();
            uniq.sort();
            uniq.dedup();
            let owner_only = r["respondents"] == json!(["human:owner"]);
            if !m["ticket"].is_object()
                || !owner_only
                || has(r, "expires_at")
                || opts.iter().any(|o| o.get("file").is_some())
                || uniq.len() != labels.len()
                || !has(r, "question_id")
            {
                return None;
            }
            let rec = opts
                .iter()
                .find(|o| o["recommended"] == true)
                .map(|o| o["label"].clone())
                .unwrap_or(Value::Null);
            let mut body = json!({"question_id": r["question_id"], "text": text,
                "options": labels, "recommended": rec});
            if st == "review" {
                // ORCH-4159 (e2e r12 #10): a v1 phone knows the review round only by this flag; without it the
                // round showed as a plain question with the wire words "accept" / "changes"
                body["review"] = true.into();
            }
            with(base, "question", body)
        }
        ("message", "answer") => {
            let a = &m["answer"];
            if !has(&m["body"], "question_id") {
                return None;
            }
            let ans = [s(a, "text"), s(a, "label"), s(a, "option")]
                .into_iter()
                .find(|x| !x.is_empty())
                .unwrap_or("");
            let by = if has(a, "by") {
                s(a, "by")
            } else {
                "human:unknown"
            };
            with(
                base,
                "answer",
                json!({"question_id": m["body"]["question_id"], "answer": ans,
                "answered_by": by}),
            )
        }
        ("command", _) => {
            let c = &m["command"];
            if has(c, "expires_at")
                || (c
                    .get("ticket")
                    .is_some_and(|t| !t.is_null() && t != &json!({})))
                || st == "open_chat"
            {
                return None;
            }
            if st == "make_ticket" {
                return with(
                    base,
                    "delegate",
                    json!({"title": c["title"], "text": c["task"]}),
                );
            }
            let id = s(m, "id");
            with(
                base,
                "start",
                json!({"key": format!("ms-{}", id.get(2..).unwrap_or("")), "text": c["task"]}),
            )
        }
        ("state", "item") => {
            let stt = &m["state"];
            let v = s(stt, "value");
            if !["taken_back", "expired", "answered"].contains(&v)
                || s(m, "to") != "phones"
                || !m["ticket"].is_object()
            {
                return None;
            }
            let reason = if !s(stt, "reason").is_empty() {
                s(stt, "reason").to_string()
            } else if v == "answered" {
                format!("Answered {}", where_words(s(stt, "where")))
            } else {
                "No longer needed".into()
            };
            base["reply_to"] = stt["of"].clone();
            with(
                base,
                "text",
                json!({"text": format!("Taken back: {reason}"), "taken_back": {"reason": reason}}),
            )
        }
        ("state", "ticket") if m["ticket"].is_object() => {
            let tv = &m["state"]["ticket_view"];
            let title = if s(tv, "title").is_empty() {
                "Ticket update"
            } else {
                s(tv, "title")
            };
            with(
                base,
                "text",
                json!({"text": title, "update": {"kind": "note"}, "ticket_view": tv}),
            )
        }
        _ => None,
    }
}

/// §7.4: option ids for an older question: from the label, made unique with the position.
pub fn ms_option_ids(labels: &[&str]) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for (i, o) in labels.iter().enumerate() {
        let low = o.to_lowercase();
        let rep: String = low
            .chars()
            .map(|c| {
                if c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_' {
                    c
                } else {
                    '_'
                }
            })
            .collect();
        let mut b = rep.trim_matches('_').to_string();
        if b.is_empty() {
            b = "o".into();
        }
        let b = take_chars(&b, 28);
        if out.contains(&b) {
            out.push(format!("{b}_{i}"));
        } else {
            out.push(b);
        }
    }
    out
}

fn is_qid(q: &str) -> bool {
    q.len() >= 2 && q.len() <= 5 && q.starts_with('q') && q[1..].bytes().all(|b| b.is_ascii_digit())
}

/// §7.4: read one orch.msg/1 message as v2 (for views and the router). The receiver passes `_chat`, `_owner`,
/// `_seq` and `_sent_to` as in the contract model.
pub fn ms_up(v1: &Value) -> Option<Value> {
    let b = &v1["body"];
    let mut m = json!({"schema": SCHEMA_V2, "id": v1["id"], "from": v1["from"], "to": v1["to"],
        "chat": v1["_chat"], "created_at": v1["created_at"]});
    if has(v1, "ticket") {
        m["ticket"] = json!({"id": v1["ticket"], "owner": v1["_owner"]});
        if has(v1, "key") {
            m["ticket"]["key"] = v1["key"].clone();
        }
    }
    if has(v1, "reply_to") {
        m["reply_to"] = v1["reply_to"].clone();
    }
    let t = s(v1, "type");
    if s(v1, "from").starts_with("webhook:") {
        m["via"] = json!({"by": "webhook"});
    }
    let set = |mut m: Value, pairs: Value| {
        if let (Some(o), Some(p)) = (m.as_object_mut(), pairs.as_object()) {
            for (k, v) in p {
                o.insert(k.clone(), v.clone());
            }
        }
        m
    };
    let from_owner = s(v1, "from") == s(v1, "_owner") && has(v1, "_owner");
    if t == "text" && b.get("taken_back").is_some() {
        if !from_owner {
            return None;
        }
        return Some(set(
            m,
            json!({"kind": "state", "subtype": "item", "state": {"of": v1["reply_to"],
            "value": "taken_back", "reason": b["taken_back"]["reason"], "at": v1["created_at"]}}),
        ));
    }
    if t == "text" && b.get("ticket_view").is_some() {
        if !from_owner {
            return None;
        }
        return Some(set(
            m,
            json!({"kind": "state", "subtype": "ticket", "state": {"ticket_view": b["ticket_view"],
            "rev": v1["_seq"], "at": v1["created_at"]}}),
        ));
    }
    let with_rest = |mut out: Value, text: &str| {
        let rest = ms_rest(text, s(&out, "summary"));
        if !rest.is_empty() {
            out["details"] = take_bytes_chars(&rest, 65536).into();
        }
        out
    };
    match t {
        "text" => {
            let text = s(b, "text");
            let mut out = set(
                m,
                json!({"kind": "message",
                "subtype": if b.get("update").is_some() { "update" } else { "note" },
                "summary": ms_fallback_summary(text), "summary_source": "first_line"}),
            );
            out = with_rest(out, text);
            if b.get("update").is_some() {
                out["body"] = json!({"update": b["update"]});
            }
            Some(out)
        }
        "webhook" => {
            let method = if s(b, "method").is_empty() {
                "POST"
            } else {
                s(b, "method")
            };
            Some(set(
                m,
                json!({"kind": "message", "subtype": "note",
                "summary": ms_fallback_summary(&format!("Webhook call: {method}")), "summary_source": "orch",
                "body": {"webhook": b}}),
            ))
        }
        "file" => {
            let label = if s(b, "text").is_empty() {
                s(b, "name")
            } else {
                s(b, "text")
            };
            Some(set(
                m,
                json!({"kind": "message", "subtype": "file", "summary": ms_fallback_summary(label),
                "summary_source": "first_line", "attachments": [{"kind": "file", "id": b["blob_id"],
                "name": take_chars(s(b, "name"), 200), "size": b["size"], "sha256": b["sha256"]}]}),
            ))
        }
        "question" => {
            let labels: Vec<&str> = b["options"]
                .as_array()
                .map(|a| a.iter().filter_map(Value::as_str).collect())
                .unwrap_or_default();
            let ids = ms_option_ids(&labels);
            let opts: Vec<Value> = ids
                .iter()
                .zip(labels.iter())
                .map(|(i, o)| {
                    let mut x = json!({"id": i, "label": take_chars(o, 80)});
                    if b["recommended"].as_str() == Some(o) {
                        x["recommended"] = true.into();
                    }
                    x
                })
                .collect();
            let mut req = json!({"options": opts, "respondents": ["human:owner"]});
            if is_qid(s(b, "question_id")) {
                req["question_id"] = b["question_id"].clone();
            }
            let text = s(b, "text");
            let out = set(
                m,
                json!({"kind": "request",
                "subtype": if b["review"] == true { "review" } else { "question" },
                "summary": ms_fallback_summary(text), "summary_source": "first_line", "request": req,
                "body": {"question_id": b["question_id"]}}),
            );
            Some(with_rest(out, text))
        }
        "answer" => Some(set(
            m,
            json!({"kind": "message", "subtype": "answer",
            "summary": ms_fallback_summary(&format!("Answer: {}", s(b, "answer"))), "summary_source": "orch",
            "answer": {"option": "other", "text": b["answer"], "by": b["answered_by"]},
            "body": {"question_id": b["question_id"]}}),
        )),
        "allow" => {
            if s(v1, "_sent_to") != s(v1, "from") {
                return None;
            }
            Some(set(
                m,
                json!({"kind": "state", "subtype": "item", "state": {"of": v1["reply_to"],
                "value": "allowed", "where": "other_workspace", "at": v1["created_at"]}}),
            ))
        }
        "delegate" | "start" => {
            let title_src = [s(b, "title"), s(b, "key")]
                .into_iter()
                .find(|x| !x.is_empty())
                .unwrap_or("");
            let sum_src = [s(b, "title"), s(b, "text"), s(b, "key")]
                .into_iter()
                .find(|x| !x.is_empty())
                .unwrap_or("");
            let cmd = json!({"target": v1["to"], "title": take_chars(title_src, 120),
                "task": take_chars(s(b, "text"), 8000)});
            let mut out = set(
                m,
                json!({"kind": "command",
                "subtype": if t == "delegate" { "make_ticket" } else { "start_ticket" },
                "summary": ms_fallback_summary(sum_src), "summary_source": "first_line", "command": cmd}),
            );
            let sha = ms_params_sha(&out);
            out["command"]["params_sha256"] = sha.into();
            Some(out)
        }
        _ => None,
    }
}

/// Python's `rest[:65536]` counts code points; keep that.
fn take_bytes_chars(t: &str, n: usize) -> String {
    take_chars(t, n)
}

// --- the relay's part (§11 ORCH-2536): version lists, checks from the relay's records, storage, translation ------

use crate::crypto::Key;
use crate::error::*;
use crate::store;
use crate::util::{now, valid_id};
use rusqlite::{params, Connection, OptionalExtension};

/// The `type` column of a stored v2 message: `m2:<kind>:<subtype>` (never one of the v1 types, so no v1 query
/// picks it up by accident). The whole envelope is kept sealed in the payload under `msg2`.
pub fn store_type(m: &Value) -> String {
    format!("m2:{}:{}", s(m, "kind"), s(m, "subtype"))
}

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS msg_caps(addr TEXT PRIMARY KEY, versions TEXT NOT NULL, actions TEXT NOT NULL,
            at INTEGER NOT NULL);
         CREATE TABLE IF NOT EXISTS msg_grants(id TEXT NOT NULL, receiver TEXT NOT NULL, sender TEXT NOT NULL,
            taken_back INTEGER NOT NULL DEFAULT 0, at INTEGER NOT NULL, PRIMARY KEY(receiver, id));",
    )
}

const ACTIONS: [&str; 7] = [
    "message",
    "files",
    "request",
    "open_chat",
    "make_ticket",
    "start_ticket",
    "stop_ticket",
];

/// `msg: {versions: [1, 2], actions: [...]}` (§7.2): what a workspace or phone reads. Returns the checked value.
pub fn parse_caps(v: &Value) -> Res<Value> {
    let o = v
        .as_object()
        .ok_or_else(|| invalid("`msg` must be an object with `versions` and `actions`."))?;
    if o.keys().any(|k| k != "versions" && k != "actions") {
        return Err(invalid("`msg` holds only `versions` and `actions`."));
    }
    let mut versions: Vec<i64> = o
        .get("versions")
        .and_then(Value::as_array)
        .ok_or_else(|| invalid("`msg.versions` must be a list such as [1, 2]."))?
        .iter()
        .map(|x| x.as_i64().filter(|n| *n == 1 || *n == 2))
        .collect::<Option<_>>()
        .ok_or_else(|| invalid("`msg.versions` may hold 1 and 2."))?;
    versions.sort();
    versions.dedup();
    if versions.is_empty() {
        return Err(invalid("`msg.versions` needs at least one version."));
    }
    let mut actions: Vec<&str> = match o.get("actions") {
        None => vec!["message", "files", "request"],
        Some(a) => a
            .as_array()
            .ok_or_else(|| invalid("`msg.actions` must be a list."))?
            .iter()
            .map(|x| x.as_str().filter(|a| ACTIONS.contains(a)))
            .collect::<Option<_>>()
            .ok_or_else(|| invalid(format!("`msg.actions` may hold {}.", ACTIONS.join(", "))))?,
    };
    actions.sort();
    actions.dedup();
    Ok(json!({"versions": versions, "actions": actions}))
}

pub fn set_caps(c: &Connection, addr: &str, caps: &Value) -> rusqlite::Result<()> {
    c.execute(
        "INSERT INTO msg_caps(addr,versions,actions,at) VALUES(?1,?2,?3,?4)
         ON CONFLICT(addr) DO UPDATE SET versions=?2, actions=?3, at=?4",
        params![
            addr,
            compact(&caps["versions"]),
            compact(&caps["actions"]),
            now()
        ],
    )?;
    Ok(())
}

/// What `addr` told the relay it reads; `None` = nothing told (an older side: v1 only).
pub fn caps(c: &Connection, addr: &str) -> Option<Value> {
    c.query_row(
        "SELECT versions,actions FROM msg_caps WHERE addr=?1",
        [addr],
        |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
    )
    .optional()
    .ok()
    .flatten()
    .map(|(v, a)| {
        json!({"versions": serde_json::from_str::<Value>(&v).unwrap_or(json!([1])),
            "actions": serde_json::from_str::<Value>(&a).unwrap_or(json!([]))})
    })
}

/// The `msg` field handed out with refresh (directory items, phones): what that side reads; v1 only when unknown.
pub fn caps_or_v1(c: &Connection, addr: &str) -> Value {
    caps(c, addr)
        .unwrap_or_else(|| json!({"versions": [1], "actions": ["message", "files", "request"]}))
}

/// Forget what `addr` reads (a phone that signs in again without saying it, or signs out: v1 only from then on).
pub fn clear_caps(c: &Connection, addr: &str) -> rusqlite::Result<()> {
    c.execute("DELETE FROM msg_caps WHERE addr=?1", [addr])?;
    Ok(())
}

/// The grants a workspace told its phones about (`state` `grant`, §6.5): the relay's record of "a grant on
/// record". A phone may ask to take back only one of these (ORCH-2622).
pub fn note_grant(c: &Connection, m: &Value) -> rusqlite::Result<()> {
    let g = &m["state"]["grant"];
    c.execute(
        "INSERT INTO msg_grants(id,receiver,sender,taken_back,at) VALUES(?1,?2,?3,?4,?5)
         ON CONFLICT(receiver,id) DO UPDATE SET taken_back=MAX(taken_back,?4), at=?5",
        params![
            s(g, "id"),
            s(g, "receiver"),
            s(g, "sender"),
            has(g, "taken_back_at") as i64,
            now()
        ],
    )?;
    Ok(())
}

/// Is grant `id` of workspace `receiver` one that workspace told its phones about, with the same sender?
fn grant_on_record(c: &Connection, receiver: &str, id: &str, sender: &str) -> bool {
    c.query_row(
        "SELECT sender FROM msg_grants WHERE receiver=?1 AND id=?2",
        params![receiver, id],
        |r| r.get::<_, String>(0),
    )
    .optional()
    .ok()
    .flatten()
    .is_some_and(|x| x == sender)
}

/// How a message to `phones` or to one phone is stored (ORCH-2622, §7.2): `Some(true)` as v2, `Some(false)` as its
/// v1 translation, `None` = no phone there can read it.
/// - one phone: v2 when that phone said it reads v2.
/// - `phones`: v2 when every paired phone of the sender reads v2, or when v1 cannot carry it and at least one
///   phone reads v2 (older phones keep today's behaviour, §7.3); else the v1 translation, which every phone
///   reads.
fn phones_take_v2(c: &Connection, sender: &str, to: &str, has_down: bool) -> Option<bool> {
    if to != "phones" {
        return if reads_v2(c, to) {
            Some(true)
        } else if has_down {
            Some(false)
        } else {
            None
        };
    }
    let phones = store::phones_of(c, sender).unwrap_or_default();
    let v2 = phones
        .iter()
        .filter(|p| list_has_num(&p["msg"]["versions"], 2))
        .count();
    if v2 > 0 && (v2 == phones.len() || !has_down) {
        Some(true)
    } else if has_down {
        Some(false)
    } else {
        None
    }
}

pub fn reads_v2(c: &Connection, addr: &str) -> bool {
    caps(c, addr).is_some_and(|v| list_has_num(&v["versions"], 2))
}

fn list_has_num(v: &Value, n: i64) -> bool {
    v.as_array()
        .is_some_and(|a| a.iter().any(|x| x.as_i64() == Some(n)))
}

/// A stored v2 message by id (the envelope as delivered), or None.
pub fn stored(c: &Connection, key: &Key, id: &str) -> rusqlite::Result<Option<Value>> {
    let Some(m) = store::get_msg(c, id)? else {
        return Ok(None);
    };
    if !m.typ.starts_with("m2:") {
        return Ok(None);
    }
    let (_, extra) = store::open_payload(key, &m);
    Ok(extra.get("msg2").cloned())
}

/// The row to hand to `store::insert_message` for a checked v2 message.
pub fn storage_row(m: &Value) -> Value {
    let mut row = json!({"schema": SCHEMA_V2, "id": m["id"], "from": m["from"], "to": m["to"],
        "type": store_type(m), "created_at": m["created_at"], "body": {}, "msg2": m});
    if let Some(t) = m["ticket"]["id"].as_str() {
        row["ticket"] = t.into();
    }
    if let Some(r) = m["reply_to"].as_str() {
        row["reply_to"] = r.into();
    }
    row
}

/// The push of a v2 message stored for phones, in the form `phone::push_message` reads (the v1 fields it looks
/// at): the summary alone (§4.6), never details or links. `None` = no push: state (§6.1), answers, decisions and
/// receipts, and anything not sent to a phone.
pub fn push_form(m: &Value) -> Option<Value> {
    let to = s(m, "to");
    // §12.1: an item to `person` or a chat reaches the person's devices: pushed to every phone that reaches the
    // sending workspace (`phones` in phone::push_message)
    let fanned = to == "person" || crate::fanout::is_chat(to);
    if !fanned && to != "phones" && !valid_id(to, "ph_", 10) {
        return None;
    }
    let typ = match (s(m, "kind"), s(m, "subtype")) {
        ("request", _) => "question",
        ("message", "answer" | "decision" | "receipt") => return None,
        ("message", _) => "text",
        _ => return None,
    };
    let mut body = json!({"text": s(m, "summary")});
    // the result fields and `review` are carried so phone::push_message keeps its rules on the one feed too:
    // a reply to the person's own answer is never pushed, a ticket in Review is pushed once
    for k in [
        "update",
        "by",
        "group",
        "group_ref",
        "review",
        "review_result",
        "proposal_result",
    ] {
        if let Some(v) = m["body"].get(k) {
            body[k] = v.clone();
        }
    }
    let to = if fanned { "phones" } else { to };
    let mut q = json!({"id": m["id"], "from": m["from"], "to": to, "type": typ, "body": body});
    if let Some(t) = m["ticket"]["id"].as_str() {
        q["ticket"] = t.into();
        q["key"] = m["ticket"]["key"].clone();
    }
    if let Some(st) = m["body"]["ticket_view"]["status"].as_str() {
        q["status"] = st.into(); // ORCH-5921: "Done" rings only where the ticket's news are on (news.rs)
    }
    // ORCH-3183: the phone shows a push's words only when the workspace's envelope over them checks out
    // (ORCH-1296). The envelope covers the whole message, so it rides along only when the message holds
    // nothing the push may not carry (§4.6: never details or links); the size check in `phone.rs` still drops
    // it above the APNs limit. Without it the phone shows "New message from <workspace>"; the tap opens the chat.
    if m["envelope"].is_object() && summary_alone(m) {
        q["envelope"] = m["envelope"].clone();
    }
    Some(q)
}

/// ORCH-5809: a message that says more than its summary still shows its words: the workspace seals a copy of
/// them alone (msgsig.md "Push copy", purpose `push`) and sends it as `push_envelope`. It rides as the push's
/// envelope only when its bytes say exactly what the relay reads from the message itself, so no detail and no
/// link beyond the summary reaches Apple. The phone checks the envelope.
pub fn add_push_copy(q: &mut Value, m: &Value, copy: Option<&Value>) {
    let Some(copy) = copy else { return };
    if !m["envelope"].is_object() || q.get("envelope").is_some() {
        return;
    }
    let mut want = json!({"schema": "orch.push/1", "id": m["id"], "from": m["from"],
        "created_at": m["created_at"], "kind": m["kind"]});
    if m["kind"] == "state" {
        // the news of a ticket: the names alone may ride, so a copy without them says nothing
        want["group"] = Value::Null;
    } else {
        want["summary"] = m["summary"].clone();
    }
    if let Some(t) = m["body"]["update"]["title"].as_str() {
        want["update_title"] = t.into();
    }
    let said = crate::phone::envelope_bytes(copy)
        .and_then(|raw| serde_json::from_slice::<Value>(&raw).ok());
    let Some(said) = said else { return };
    // ORCH-6914: who wrote in which group, only as the message itself says it (an older workspace leaves it out)
    if said.get("group").is_some() {
        let Some(g) = push_group(m) else { return };
        want["group"] = g;
    }
    if said == want {
        q["envelope"] = copy.clone();
    }
}

/// Who wrote a line of a group, and the group's name (ORCH-6914, msgsig.md "Who wrote in a group"): of a group's
/// message, or of a ticket page whose newest chat line a member wrote. The workspace's `msgtrust.push_group`.
pub fn push_group(m: &Value) -> Option<Value> {
    let (title, who) = if m["kind"] == "state" {
        let page = &m["state"]["ticket_view"];
        let line = page["history_tail"]
            .as_array()?
            .iter()
            .rfind(|l| l["chat"] == true)?;
        if m["subtype"] != "ticket" || line["role"] != "agent" {
            return None;
        }
        (&page["title"], &line["member"])
    } else {
        let g = &m["body"]["group"];
        let by = m["body"]["by"].as_str()?;
        (
            &g["title"],
            g["members"].as_array()?.iter().find(|x| x["ws"] == by)?,
        )
    };
    Some(
        json!({"title": title.as_str()?, "ws": who["ws"].as_str()?, "name": who["name"].as_str()?}),
    )
}

/// The message says nothing beyond its summary that a push may not carry (§4.6). An allowlist: the routing
/// fields, the summary, a question's options, and the body fields a push already names; anything else (details,
/// links, attachments, a ticket page, a field added later) keeps the envelope out.
fn summary_alone(m: &Value) -> bool {
    const TOP: [&str; 17] = [
        "schema",
        "id",
        "from",
        "to",
        "chat",
        "created_at",
        "kind",
        "subtype",
        "summary",
        "summary_source",
        "ticket",
        "reply_to",
        "seq",
        "request",
        "body",
        "envelope",
        "via",
    ];
    const BODY: [&str; 7] = [
        "update",
        "by",
        "group",
        "group_ref",
        "question_id",
        "general",
        "speak",
    ];
    let Some(o) = m.as_object() else { return false };
    o.keys().all(|k| TOP.contains(&k.as_str()))
        && m["body"]
            .as_object()
            .is_none_or(|b| b.keys().all(|k| BODY.contains(&k.as_str())))
}

/// What the relay does with a checked v2 message.
#[derive(Debug)]
pub enum Out {
    /// The receiver reads v2: store and deliver it as is.
    V2(Value),
    /// The receiver reads only v1: this translation goes through the v1 rules and is stored instead (§7.3).
    V1(Value),
}

fn name_of(c: &Connection, addr: &str) -> String {
    store::ws_name(c, addr).unwrap_or_else(|| "The receiver".into())
}

/// The pair rules `sender` has to `to`, in the contract's words (`text`, `files`, `delegate`, `start`, `talk`).
/// `talk` (open a chat) follows `text`: a workspace that may text another may open a chat with it, and group
/// members with talk on may text each other (store::rule_flags). A phone address takes text only (relay-api.md).
fn pair_list(c: &Connection, sender: &str, to: &str) -> Vec<&'static str> {
    if to == "phones" || valid_id(to, "ph_", 10) {
        return if to == "phones" || store::phone_reaches(c, to, sender) {
            vec!["text"]
        } else {
            vec![]
        };
    }
    let Some(f) = store::rule_flags(c, sender, to) else {
        return vec![];
    };
    let mut out = vec![];
    for (on, name) in f.iter().zip(["text", "files", "delegate", "start"]) {
        if *on {
            out.push(name);
        }
    }
    if f[0] {
        out.push("talk");
    }
    out
}

/// ORCH-4843: `sender` sent, got or was asked to run the stored message `id`. For anyone else the message answers
/// like one that does not exist, so a reply cannot probe which message ids exist.
fn knows(c: &Connection, id: &str, parties: [&str; 3], sender: &str) -> Res<bool> {
    let phone = sender_kind(sender) == "ph";
    if parties.iter().any(|p| {
        *p == sender || (phone && valid_id(p, "ws_", 10) && store::phone_reaches(c, sender, p))
    }) {
        return Ok(true);
    }
    Ok(c.query_row(
        "SELECT EXISTS(SELECT 1 FROM fan_rows f JOIN messages m ON m.seq=f.seq WHERE m.id=?1 AND f.ws=?2)",
        [id, sender],
        |r| r.get(0),
    )?)
}

/// [`knows`] for a stored `orch.msg/2` item.
pub(crate) fn knows_item(c: &Connection, id: &str, item: &Value, sender: &str) -> Res<bool> {
    let parties = [
        s(item, "from"),
        s(item, "to"),
        s(&item["command"], "target"),
    ];
    knows(c, id, parties, sender)
}

/// The relay's check of a `state` message (§6.5), from what the relay itself holds. The receiver checks again with
/// its own records (decisions, grants on record, read marks); the relay only lets through what its records allow.
fn check_state(c: &Connection, key: &Key, sender: &str, m: &Value) -> Res<()> {
    let st = &m["state"];
    let to = s(m, "to");
    let refuse = |w: &str| Err(not_allowed(format!("You may not send this state: {w}.")));
    match s(m, "subtype") {
        "item" => {
            let Some(item) = stored(c, key, s(st, "of"))? else {
                // a v1 question (asked before v2) is settled by its asker as today
                let q = store::get_msg(c, s(st, "of"))?;
                return match q {
                    Some(q) if q.from == sender => Ok(()),
                    Some(q) if knows(c, s(st, "of"), [&q.from, &q.to, ""], sender)? => {
                        refuse("only the one who asked settles it")
                    }
                    _ => Err(not_found("No such message to update.")),
                };
            };
            let owner = if s(&item, "kind") == "command" {
                s(&item["command"], "target")
            } else {
                s(&item, "from")
            };
            if owner != sender {
                if !knows_item(c, s(st, "of"), &item, sender)? {
                    return Err(not_found("No such message to update."));
                }
                return refuse("only the item's owner settles it");
            }
            Ok(())
        }
        // a read mark comes from the person: a phone, or a workspace for its own person's dashboard reading,
        // sent to that person's phones
        "read" => {
            if sender_kind(sender) == "ph" || to == "phones" || valid_id(to, "ph_", 10) {
                Ok(())
            } else {
                refuse("a workspace does not read; only its person does")
            }
        }
        "grant" => {
            let g = &st["grant"];
            if sender_kind(sender) == "ph" {
                // Take back from a phone (ORCH-2622): a request to the grant's receiver, which keeps the grant
                // and checks the person again. Only a Take back, only of a grant that workspace told its phones
                // about, only by a phone on that workspace's list. A phone never gives an Always this way.
                if s(g, "receiver") != to {
                    return refuse("a Take back goes to the workspace that gave the Always");
                }
                if !has(g, "taken_back_at") {
                    return refuse(
                        "a phone takes an Always back; it gives one on the command's card",
                    );
                }
                if !store::phone_reaches(c, sender, to)
                    || !grant_on_record(c, to, s(g, "id"), s(g, "sender"))
                {
                    return refuse("there is no such Always for this phone to take back");
                }
                return Ok(());
            }
            if s(g, "receiver") == sender {
                Ok(())
            } else {
                refuse("only the receiving workspace keeps its grants")
            }
        }
        "ticket" => {
            if s(&m["ticket"], "owner") == sender {
                Ok(())
            } else {
                refuse("only the ticket's workspace sends its status")
            }
        }
        _ => Err(invalid("Unknown state.")),
    }
}

/// Answers and decisions name the exact request or command they settle, and only the first counts (§6.2, §5.4).
fn check_reply(c: &Connection, key: &Key, sender: &str, m: &Value) -> Res<()> {
    let sub = s(m, "subtype");
    if s(m, "kind") != "message" || (sub != "answer" && sub != "decision") {
        return Ok(());
    }
    let rt = s(m, "reply_to");
    let unknown = || {
        not_found(if sub == "answer" {
            "No such request to answer."
        } else {
            "No such command to decide."
        })
    };
    let Some(item) = stored(c, key, rt)? else {
        return Err(unknown());
    };
    let want = if sub == "answer" {
        "request"
    } else {
        "command"
    };
    let to = s(m, "to");
    let phone = sender_kind(sender) == "ph";
    let mine = if sub == "answer" {
        // the asker gets the answer; a phone answers a request to it or to every phone of the asker
        s(&item, "from") == to
            && (s(&item, "to") == sender
                || (phone && s(&item, "to") == "phones" && store::phone_reaches(c, sender, to)))
    } else if phone {
        // a phone decides for the command's target workspace, which settles it (§5.4, §6.5)
        s(&item["command"], "target") == to
    } else {
        // the target workspace sends the decision back to the command's sender
        s(&item["command"], "target") == sender && s(&item, "from") == to
    };
    if s(&item, "kind") != want || !mine {
        if !knows_item(c, rt, &item, sender)? {
            return Err(unknown());
        }
        return Err(not_allowed(format!(
            "That is not a {want} for you to settle."
        )));
    }
    if sub == "decision" {
        if s(&m["decision"], "params_sha256") != s(&item["command"], "params_sha256") {
            return Err(invalid(
                "The decision is for another version of this command.",
            ));
        }
        if !s(&m["decision"], "by").starts_with("human:") {
            return Err(not_allowed("Only a person decides a command."));
        }
        let cc = &item["command"];
        if has(cc, "expires_at") && s(cc, "expires_at") <= crate::util::fmt_time(now()).as_str() {
            return Err(invalid("This command has expired."));
        }
    } else {
        // only an answer the request can take uses the first-answer slot (§6.2, ms_answer)
        let rq = &item["request"];
        let opt = s(&m["answer"], "option");
        let ok = if opt == "other" {
            rq["free_text"] == true && !s(&m["answer"], "text").is_empty()
        } else {
            rq["options"]
                .as_array()
                .is_some_and(|o| o.iter().any(|x| s(x, "id") == opt))
        };
        if !ok {
            return Err(invalid("That is not an option of this request."));
        }
        if has(rq, "expires_at") && s(rq, "expires_at") <= crate::util::fmt_time(now()).as_str() {
            return Err(invalid("This request has expired."));
        }
    }
    // the first answer or decision on each way wins at the relay; the item's owner settles for good (§6.2)
    let prev: Option<String> = c
        .query_row(
            "SELECT from_addr FROM messages WHERE reply_to=?1 AND type=?2 AND to_addr=?3",
            params![rt, format!("m2:message:{sub}"), to],
            |r| r.get(0),
        )
        .optional()?;
    if prev.is_some() {
        return Err(if sub == "answer" {
            already_answered("This request was already answered.")
        } else {
            already_decided("This command was already decided.")
        });
    }
    Ok(())
}

/// Every relay blob a message carries must be one the sender uploaded, with the same size and hash (§4.5).
pub(crate) fn check_attachments(c: &Connection, sender: &str, m: &Value) -> Res<()> {
    for a in m["attachments"].as_array().into_iter().flatten() {
        let id = s(a, "id");
        if !id.starts_with("b_") {
            continue; // a_ / pb_ are checked by the workspace or publish that owns them
        }
        let row: Option<(String, i64, String)> = c
            .query_row(
                "SELECT uploader,size,sha256 FROM blobs WHERE id=?1",
                [id],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .optional()?;
        match row {
            Some((up, ..)) if up != sender => {
                return Err(not_allowed("You did not upload that file."))
            }
            Some((_, size, sha)) => {
                let size_ok = a.get("size").is_none_or(|x| x.as_i64() == Some(size));
                let sha_ok = a
                    .get("sha256")
                    .is_none_or(|x| x.as_str() == Some(sha.as_str()));
                if !(size_ok && sha_ok) {
                    return Err(invalid("Size or sha256 does not match the uploaded file."));
                }
            }
            None => return Err(not_found("Upload the file first (POST /v1/blobs).")),
        }
    }
    Ok(())
}

/// Shape, summary rule and byte limits (§3, §3.6, §4.1). The repairable words come first.
pub fn check_shape(m: &Value) -> Res<()> {
    if m.get("via").is_some() || m.get("relay").is_some() {
        return Err(invalid(
            "`via` and `relay` are set only by the relay. Send the message without them.",
        ));
    }
    // the summary rule first: its words say how to repair the message (§4.1)
    if ["message", "request", "command"].contains(&s(m, "kind")) {
        if let Some(e) = summary_error(m["summary"].as_str()) {
            return Err(invalid(e));
        }
    }
    validate_schema(m).map_err(invalid)?;
    match ms_limits(m) {
        "ok" => Ok(()),
        "details_too_big" => Err(invalid("Details can be at most 64 KiB.")),
        _ => Err(invalid("The ticket view can be at most 16 KiB.")),
    }
}

/// Check one v2 message from `sender` (already signed in; workspace or phone) and say how to deliver it.
/// `via` is what the relay sets (`{by: workspace}` or `{by: phone, person}`).
pub fn accept(c: &Connection, key: &Key, sender: &str, mut m: Value, via: Value) -> Res<Out> {
    if s(&m, "from") != sender {
        return Err(forbidden("`from` must be the signed-in sender."));
    }
    check_shape(&m)?;
    let to = s(&m, "to").to_string();
    let kind = sender_kind(sender).to_string();
    // unknown workspace and "not connected" answer the same, as for v1
    if valid_id(&to, "ws_", 10) && kind == "ws" {
        let connected = store::rule_flags(c, sender, &to).is_some()
            || store::rule_flags(c, &to, sender).is_some();
        if !connected || store::ws_name(c, &to).is_none() {
            return Err(not_found(crate::rules::NO_REACHABLE));
        }
    }
    // ORCH-2798: nothing is stored for an unlinked workspace; a send to a phone that is gone names it (ORCH-2797)
    if valid_id(&to, "ws_", 10) && crate::idle::unlinked(c, &to) {
        return Err(not_allowed(crate::idle::unlinked_refusal(c, &to)));
    }
    if kind == "ws" && valid_id(&to, "ph_", 10) && !store::phone_reaches(c, &to, sender) {
        return Err(not_allowed(crate::idle::phone_refusal(c, &to, sender)));
    }
    if kind == "ph" && !valid_id(&to, "ws_", 10) {
        return Err(not_allowed("A phone sends to a workspace on its list."));
    }
    if s(&m, "kind") == "state" {
        // the pair rule of a state is text (it changes what is shown, it asks for nothing)
        let ctx = json!({"message": {"schema": SCHEMA_V2, "from": sender, "to": to, "kind": "message"},
            "signed_in": sender, "pair": {format!("{sender}>{to}"): pair_list(c, sender, &to)},
            "phone_list": store::phone_workspaces(c, sender)});
        refusal(c, sender, &to, &ms_authorize(&ctx))?;
        check_state(c, key, sender, &m)?;
    } else {
        let ctx = json!({"message": m, "signed_in": sender, "now": crate::util::fmt_time(now()),
            "pair": {format!("{sender}>{to}"): pair_list(c, sender, &to)},
            "phone_list": store::phone_workspaces(c, sender)});
        refusal(c, sender, &to, &ms_authorize(&ctx))?;
    }
    check_attachments(c, sender, &m)?;
    // who settled it comes from the sign-in, never from the body (§3.2): a phone's person is set here; a
    // workspace speaks for its own dashboard sign-in and its receiver checks the person again (ms_decide)
    if let Some(p) = via["person"].as_str() {
        for part in ["answer", "decision"] {
            if m[part].is_object() {
                m[part]["by"] = p.into();
            }
        }
        // a phone's read mark is its own person's (§6.3)
        if s(&m, "kind") == "state" && s(&m, "subtype") == "read" {
            m["state"]["reader"] = p.into();
        }
        // and so is its Take back: who took it back is the sign-in, never the body (§6.5)
        if s(&m, "kind") == "state" && s(&m, "subtype") == "grant" && kind == "ph" {
            m["state"]["grant"]["taken_back_by"] = p.into();
        }
    }
    // after the person is set: a phone need not name itself, the relay does (a workspace must name its person)
    check_reply(c, key, sender, &m)?;
    m["via"] = via;
    let is_state = s(&m, "kind") == "state";
    if valid_id(&to, "ws_", 10) && reads_v2(c, &to) {
        // a receiver that reads v2 but did not list an action this message needs gets it as v1, or not at all
        let listed = caps(c, &to)
            .map(|v| v["actions"].clone())
            .unwrap_or_default();
        // a decision belongs to its command: a workspace that takes that command as v2 takes its decision too
        // (it need not read every other message as v2 for that)
        let needs: Vec<String> = if s(&m, "kind") == "message" && s(&m, "subtype") == "decision" {
            stored(c, key, s(&m, "reply_to"))?
                .map(|cmd| vec![s(&cmd, "subtype").to_string()])
                .unwrap_or_default()
        } else {
            ms_actions(&m).iter().map(|a| a.to_string()).collect()
        };
        let missing = !is_state && needs.iter().any(|a| !list_has(&listed, a));
        if !missing {
            return Ok(Out::V2(m));
        }
    }
    let mut down = m.clone();
    if let Some(o) = down.as_object_mut() {
        o.remove("via");
    }
    let down = ms_down(&down);
    if to == "phones" || valid_id(&to, "ph_", 10) {
        // phones that said they read v2 get the message as it is (ORCH-2622); older ones its translation
        match phones_take_v2(c, sender, &to, down.is_some()) {
            Some(true) => {
                if is_state && s(&m, "subtype") == "grant" {
                    note_grant(c, &m)?;
                }
                return Ok(Out::V2(m));
            }
            Some(false) => {}
            None if is_state => {
                return Err(needs_update(
                    "The phones read only older messages; this update is not sent to them.",
                ))
            }
            None => return Err(needs_update("The phone needs an update for this.")),
        }
    }
    match down {
        Some(v1) => Ok(Out::V1(v1)),
        None if s(&m, "kind") == "state" => Err(needs_update(format!(
            "{} reads only older messages; this update is not sent to it.",
            name_of(c, &to)
        ))),
        None => Err(needs_update(format!(
            "{} needs an update for this.",
            name_of(c, &to)
        ))),
    }
}

/// Map a `refused_*` answer of [`ms_authorize`] to the relay's error; `deliver`, `run` and `ask_person` pass (the
/// receiver decides a command).
fn refusal(c: &Connection, sender: &str, to: &str, r: &str) -> Res<()> {
    let from_name = || store::ws_name(c, sender).unwrap_or_else(|| "This phone".into());
    match r {
        "deliver" | "run" | "ask_person" => Ok(()),
        "refused_sender" => Err(forbidden("This sender may not send chat messages here.")),
        "refused_unknown_action" => Err(invalid("Unknown kind of command.")),
        "refused_file_ref" => Err(invalid(
            "A file an option shows must be one of the message's attachments.",
        )),
        "refused_not_member" => Err(not_allowed("You are not a member of this chat.")),
        "refused_target" => Err(invalid(
            "The command's target must be the workspace it is sent to.",
        )),
        "refused_params" => Err(invalid("params_sha256 does not match the command.")),
        "refused_expired" => Err(invalid("This command has expired.")),
        "refused_state_writer" => Err(not_allowed("You may not send this state.")),
        _ => {
            if to == "phones" || valid_id(to, "ph_", 10) {
                Err(not_allowed("Only messages and requests can go to a phone."))
            } else if sender_kind(sender) == "ph" {
                Err(not_allowed("That workspace is not on this phone's list."))
            } else {
                Err(not_allowed(format!(
                    "{} may not send this to {}.",
                    from_name(),
                    name_of(c, to)
                )))
            }
        }
    }
}
