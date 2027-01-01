//! Relay fan-out (message-standard.md §12, owner 2 Dec 2026): the relay's copy of the `ms_*` model of §12.10,
//! replayed against `contracts/vectors/message-standard-fanout-v1.json` (tests/message_standard_fanout.rs).
//!
//! Pure functions over JSON values, like `msgv2.rs`. The routes in `feed.rs` call the same steps with what the
//! database holds (`reach`, `settle_step`, `owner_may_move`, `mark_step`), so the vectors test the rules the relay
//! runs, not a second copy.
use crate::msgv2::{ms_answer, ms_decide, SETTLED};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::collections::{BTreeSet, HashMap};

pub type Set = BTreeSet<String>;

const RUN: [&str; 3] = ["started", "finished", "failed"];

/// What this relay serves beyond the base API (relay-api.md "What the relay serves"): §12 fan-out, sent in
/// `GET /v1/whoami` and `GET /v1/refresh`. Always on since the cut-over (ORCH-2836): there is no switch.
/// `chat_seq` (ORCH-3186, §12.11): an item to `person` may carry the host's `seq` on top of its signed bytes.
/// `push_copy` (ORCH-5809): `POST /v1/messages` may carry `push_envelope`, the signed words of the push.
/// `stop_ticket` (ORCH-5928, §5.7): a device may stop a helper, and a ticket view may name its `run`.
/// `push_group` (ORCH-6914): that copy may name who wrote in which group, and a ticket page's lines a `member`.
pub const SERVES: [&str; 5] = [
    "fanout",
    "chat_seq",
    "push_copy",
    "stop_ticket",
    "push_group",
];

fn s<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(Value::as_str).unwrap_or("")
}

fn id_of(x: &str, prefix: &str, n: usize) -> bool {
    x.len() == prefix.len() + n
        && x.starts_with(prefix)
        && x[prefix.len()..]
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
}

pub fn is_ws(x: &str) -> bool {
    id_of(x, "ws_", 10)
}

/// A phone or a browser: both are devices with a `ph_` id.
pub fn is_device(x: &str) -> bool {
    id_of(x, "ph_", 10)
}

pub fn is_chat(x: &str) -> bool {
    id_of(x, "c_", 16)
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

fn settled_or_run(v: &str) -> bool {
    SETTLED.contains(&v) || RUN.contains(&v)
}

/// §6.3: the id of a ticket's chat: `c_` + the first 16 hex characters of SHA-256("<workspace id>/<ticket id>").
pub fn ms_chat_id(workspace: &str, ticket: &str) -> String {
    let h = hex::encode(Sha256::digest(format!("{workspace}/{ticket}").as_bytes()));
    format!("c_{}", &h[..16])
}

/// §12.1: the host registers its group chat (D6). `talk` lists "a>b" pairs that may talk.
pub fn ms_chat_register(c: &Value) -> &'static str {
    let (host, chat) = (s(c, "signed_in"), s(c, "chat"));
    let members: Vec<&str> = c["members"]
        .as_array()
        .map(|a| a.iter().filter_map(Value::as_str).collect())
        .unwrap_or_default();
    if chat != ms_chat_id(host, s(c, "ticket")) {
        return "refused_not_host";
    }
    let uniq: BTreeSet<&str> = members.iter().copied().collect();
    if !members.contains(&host) || uniq.len() != members.len() || !(2..=8).contains(&members.len())
    {
        return "refused_members";
    }
    let talk: Vec<&str> = c["talk"]
        .as_array()
        .map(|a| a.iter().filter_map(Value::as_str).collect())
        .unwrap_or_default();
    let ok = members.iter().filter(|w| **w != host).all(|w| {
        talk.contains(&format!("{host}>{w}").as_str())
            && talk.contains(&format!("{w}>{host}").as_str())
    });
    if ok {
        "ok"
    } else {
        "refused_pair"
    }
}

/// §12.9: after the cut-over the relay takes only `orch.msg/2`, to a workspace, `person` or the chat. A device or a
/// webhook writes only to a workspace.
pub fn ms_cutover(m: &Value) -> &'static str {
    if s(m, "schema") != "orch.msg/2" {
        return "refused_old_format";
    }
    let (frm, to) = (s(m, "from"), s(m, "to"));
    if is_ws(to) {
        return "ok";
    }
    if !is_ws(frm) {
        return "refused_target";
    }
    if to == "person" || (is_chat(to) && to == s(m, "chat")) {
        return "ok";
    }
    "refused_target"
}

/// The largest whole number every JSON reader keeps exactly (§12.11).
pub const SEQ_MAX: i64 = (1 << 53) - 1;

/// §12.11 (ORCH-3186): the `seq` a host gives its next item in one chat: the last one it gave plus one, in a ticket
/// chat never below the ticket's chat lines at send time (§6.3). `c`: `{last, lines}`. The workspace numbers; the
/// relay only replays the rule.
pub fn ms_next_seq(c: &Value) -> i64 {
    (c["last"].as_i64().unwrap_or(0) + 1).max(c["lines"].as_i64().unwrap_or(0))
}

/// §12.11 (ORCH-3186): may the relay take a workspace item's `seq` on top of its envelope bytes? `c`: `{message`:
/// the item as posted without `envelope`, `covered`: the bytes the envelope covers, `host`: the chat's host or
/// null`}`. The item equal to its envelope bytes is the old rule ("ok"). Otherwise only `seq` may come on top, on a
/// message, request or command to `person` (or to the chat, from its host), a whole number from 1 to 2^53-1.
pub fn ms_host_seq(c: &Value) -> &'static str {
    let (m, sg) = (&c["message"], &c["covered"]);
    if m == sg {
        return "ok";
    }
    let (Some(mo), Some(so)) = (m.as_object(), sg.as_object()) else {
        return "refused_mismatch";
    };
    let mut rest = mo.clone();
    let Some(seq) = rest.remove("seq") else {
        return "refused_mismatch";
    };
    if so.contains_key("seq") || &rest != so {
        return "refused_mismatch";
    }
    if !seq.as_i64().is_some_and(|n| (1..=SEQ_MAX).contains(&n)) {
        return "refused_bad_seq";
    }
    if !["message", "request", "command"].contains(&s(m, "kind")) {
        return "refused_seq_on_state";
    }
    let to = s(m, "to");
    let host = c["host"].as_str();
    if to == "person" || (to == s(m, "chat") && host.is_some() && host == m["from"].as_str()) {
        return "ok";
    }
    "refused_not_host"
}

/// §12.3, §12.9: a sender's `via` or `relay` is refused before anything else, then the cut-over rules.
pub fn ms_ingress(m: &Value) -> &'static str {
    if m.get("via").is_some() || m.get("relay").is_some() {
        return "refused_relay_field";
    }
    ms_cutover(m)
}

/// (inboxes, workspaces whose devices see it, workspaces whose subscribers see it) of one message. `c` holds
/// `chats` (chat id -> {host, members}) and `items` (message id -> stored item) as far as this message needs them.
pub fn reach(c: &Value, m: &Value) -> Result<(Set, Set, Set), &'static str> {
    let cut = ms_cutover(m);
    if cut != "ok" {
        return Err(cut);
    }
    let (frm, to) = (s(m, "from"), s(m, "to"));
    let one = |x: &str| -> Set { [x.to_string()].into_iter().collect() };
    if to == "person" {
        // the sender's own dashboard has it already (local)
        return Ok((Set::new(), one(frm), one(frm)));
    }
    if to == s(m, "chat") && !is_ws(to) {
        let Some(ch) = c["chats"].get(s(m, "chat")).filter(|x| x.is_object()) else {
            return Err("unknown_chat");
        };
        let mem: Set = members_of(ch);
        if !mem.contains(frm) {
            return Err("refused_not_member");
        }
        if frm != s(ch, "host") {
            // a member's own item goes to the host first: it gives the seq and sends it on (D6)
            return Ok((one(s(ch, "host")), Set::new(), Set::new()));
        }
        let mut inb = mem.clone();
        inb.remove(frm);
        return Ok((inb, mem.clone(), mem));
    }
    // to one workspace: its inbox. A command's card and what a device sent also show on that workspace's devices.
    let seen = if s(m, "kind") == "command" || is_device(frm) {
        one(to)
    } else {
        Set::new()
    };
    Ok((one(to), seen, Set::new()))
}

fn members_of(ch: &Value) -> Set {
    ch["members"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

/// The workspaces one stored row reaches: whose inbox gets it, whose devices and whose subscribers see it.
#[derive(Debug, Default, Clone, PartialEq)]
pub struct Targets {
    pub inboxes: Set,
    pub devices: Set,
    pub subscribers: Set,
}

/// §12.1, §12.2: who reads one stored message (a read view, never copies). State of an item goes to everything that
/// got the item, its sender and the rest of its group chat; a read mark to the whole conversation. The writer's own
/// inbox is left out, except on state the relay wrote itself (`relay`), which the owner gets too.
pub fn fanout_targets(c: &Value, m: &Value) -> Result<Targets, &'static str> {
    let frm = s(m, "from");
    let by_relay = m.get("relay").is_some_and(|r| !r.is_null());
    let (kind, sub) = (s(m, "kind"), s(m, "subtype"));
    let (mut inb, mut dev, mut subs);
    if kind == "state" && (sub == "item" || sub == "read") {
        let mut ch = c["chats"].get(s(m, "chat")).filter(|x| x.is_object());
        if sub == "item" {
            let Some(it) = c["items"]
                .get(s(&m["state"], "of"))
                .filter(|x| x.is_object())
            else {
                return Err("unknown_item");
            };
            (inb, dev, subs) = reach(c, it)?;
            if is_ws(s(it, "from")) {
                inb.insert(s(it, "from").to_string());
            }
            ch = c["chats"].get(s(it, "chat")).filter(|x| x.is_object());
        } else {
            // read: the person's conversation with one workspace, or the group chat
            let w = if is_ws(frm) { frm } else { s(m, "to") };
            let one: Set = [w.to_string()].into_iter().collect();
            (inb, dev, subs) = (one.clone(), one.clone(), one);
        }
        if let Some(ch) = ch {
            let mem = members_of(ch);
            inb.extend(mem.iter().cloned());
            dev.extend(mem.iter().cloned());
            subs.extend(mem);
        }
    } else {
        (inb, dev, subs) = reach(c, m)?;
        if kind == "state" && (sub == "grant" || sub == "found") {
            subs = Set::new(); // an Always and a phone's search are never told to another system
        }
    }
    if !by_relay {
        inb.remove(frm);
    }
    Ok(Targets {
        inboxes: inb,
        devices: dev,
        subscribers: subs,
    })
}

/// The model's answer with device and subscriber ids (`devices` / `subscribers` of the world: `{id, workspaces}`).
pub fn ms_fanout_targets(c: &Value) -> Value {
    match fanout_targets(c, &c["message"]) {
        Err(e) => json!(e),
        Ok(t) => {
            let ids = |list: &Value, ws: &Set| -> Vec<String> {
                let mut out: Vec<String> = list
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter(|d| {
                        d["workspaces"].as_array().is_some_and(|a| {
                            a.iter().filter_map(Value::as_str).any(|w| ws.contains(w))
                        })
                    })
                    .map(|d| s(d, "id").to_string())
                    .collect();
                out.sort();
                out
            };
            json!({"inboxes": t.inboxes, "feeds": ids(&c["devices"], &t.devices),
                "subscribers": ids(&c["subscribers"], &t.subscribers)})
        }
    }
}

/// §12.2: one device's feed in the model (positions are 1-based store order): the rows it is a target of, after
/// the cursor, filtered by its list now, only rows stored since it was paired and the questions still open then.
pub fn ms_feed(c: &Value) -> Value {
    let dev = &c["device"];
    let after = c["after"].as_i64().unwrap_or(0);
    let since = dev["since"].as_i64().unwrap_or(1);
    let limit = c["limit"].as_u64().unwrap_or(100) as usize;
    let mut rows: Vec<(i64, String)> = vec![];
    let all: Vec<&Value> = c["rows"].as_array().into_iter().flatten().collect();
    let still_open = |m: &Value| {
        s(m, "kind") == "request"
            && !all.iter().take((since - 1).max(0) as usize).any(|r| {
                s(r, "kind") == "state"
                    && s(r, "subtype") == "item"
                    && r["state"]["of"] == m["id"]
                    && !["open", "read"].contains(&s(&r["state"], "value"))
            })
    };
    for (i, m) in all.iter().copied().enumerate() {
        let n = i as i64 + 1;
        if n <= after || (n < since && !still_open(m)) {
            continue;
        }
        let mut cc = c.clone();
        cc["devices"] = json!([dev]);
        cc["message"] = m.clone();
        let t = ms_fanout_targets(&cc);
        if t["feeds"]
            .as_array()
            .is_some_and(|f| f.iter().any(|x| x == &dev["id"]))
        {
            rows.push((n, s(m, "id").to_string()));
        }
    }
    let page: Vec<_> = rows.iter().take(limit).collect();
    json!({"items": page.iter().map(|(_, i)| i).collect::<Vec<_>>(),
        "next": page.last().map(|(n, _)| *n), "more": rows.len() > page.len()})
}

/// §12.5: a device's key is set only by its pairing.
pub fn ms_device_key(c: &Value) -> &'static str {
    if s(c, "route") != "pair" {
        return "refused_route";
    }
    if c.get("public_key").is_none() {
        return "paired_read_only";
    }
    if c["key_ok"] == true {
        "paired_with_key"
    } else {
        "refused_key"
    }
}

/// §12.5 in the model: every device write is signed by that device's own registered key (`envelope` there is
/// `{key_id, sig_ok}`; the routes check the real msgsig envelope).
pub fn ms_device_write(w: &Value, devices: &Value) -> &'static str {
    let Some(d) = devices
        .get(s(&w["message"], "from"))
        .filter(|d| d.is_object())
    else {
        return "refused_device";
    };
    if s(d, "key_id").is_empty() {
        return "refused_no_key";
    }
    let env = &w["envelope"];
    if s(env, "key_id") != s(d, "key_id") || env["sig_ok"] != true {
        return "refused_signature";
    }
    "ok"
}

/// What one settle does (§12.3), after signature, pair and client id were checked.
#[derive(Debug, Clone, PartialEq)]
pub enum Settle {
    /// Settled now: the item's new state (`{value, rev, where, by, at}`).
    Settled(Value),
    /// The first settled value won: `{value, where, at}` of it.
    Already(Value),
    /// Refused by the §5 / §6.2 rules (`refused_*` of ms_answer / ms_decide).
    Refused(&'static str),
}

/// The owner of an item: the target of a command, else its sender.
pub fn owner_of(item: &Value) -> &str {
    if s(item, "kind") == "command" {
        s(&item["command"], "target")
    } else {
        s(item, "from")
    }
}

/// §12.3 step 2: settle one device write `m` (its `by` set from the sign-in) on `item` whose state is `cur`
/// (`{value, rev, where?, at?}`), compare-and-set: the first settled value wins.
pub fn settle_step(item: &Value, cur: &Value, m: &Value, where_: &str, now: &str) -> Settle {
    let is_cmd = s(item, "kind") == "command";
    let person = format!("human:{}", s(m, "from"));
    let value = cur["value"].as_str().unwrap_or("open");
    let r = if is_cmd {
        ms_decide(
            &json!({"command": item, "decision": m, "state": value, "now": now,
            "signed_in_person": person, "deciders": [person]}),
        )
    } else {
        ms_answer(
            &json!({"request": item, "answer": m, "state": value, "now": now,
            "owner_person": person, "signed_in_person": person}),
        )
    };
    match r {
        "answered" | "allowed" | "refused" => Settle::Settled(json!({"value": r,
            "rev": cur["rev"].as_i64().unwrap_or(0) + 1, "where": where_, "by": person, "at": now})),
        "refused_resolved" => {
            let mut o = Map::new();
            for k in ["value", "where", "at"] {
                if let Some(v) = cur.get(k).filter(|v| !v.is_null()) {
                    o.insert(k.into(), v.clone());
                }
            }
            Settle::Already(Value::Object(o))
        }
        other => Settle::Refused(other),
    }
}

/// The model of §12.3 over a list of writes (vectors `settle`).
pub fn ms_relay_settle(c: &Value) -> Value {
    let item = &c["item"];
    let is_cmd = s(item, "kind") == "command";
    let owner = owner_of(item).to_string();
    let mut cur = c
        .get("state")
        .filter(|v| v.is_object())
        .cloned()
        .unwrap_or(json!({"value": "open", "rev": 0}));
    let mut seen: HashMap<(String, String), (String, Value)> = HashMap::new();
    let mut out = vec![];
    for w in c["writes"].as_array().into_iter().flatten() {
        let m = &w["message"];
        let chk = ms_device_write(w, &c["devices"]);
        if chk != "ok" {
            out.push(json!({"code": chk}));
            continue;
        }
        let dev = &c["devices"][s(m, "from")];
        let sub = s(m, "subtype");
        let on_list = dev["workspaces"]
            .as_array()
            .is_some_and(|a| a.iter().any(|x| x == owner.as_str()));
        if (sub == "decision") != is_cmd || s(m, "to") != owner || !on_list {
            out.push(json!({"code": "refused_pair"}));
            continue;
        }
        let cid = s(&m[sub], "client_id");
        if cid.is_empty() {
            out.push(json!({"code": "refused_no_client_id"}));
            continue;
        }
        let key = (s(m, "from").to_string(), cid.to_string());
        let content = crate::msgv2::canonical(&json!({"reply_to": m["reply_to"], sub: m[sub]}));
        if let Some((c0, r0)) = seen.get(&key) {
            let mut r = r0.clone();
            if *c0 == content {
                r["duplicate"] = true.into();
                out.push(r);
            } else {
                out.push(json!({"code": "conflict"}));
            }
            continue;
        }
        let mut signed = m.clone();
        signed[sub]["by"] = format!("human:{}", s(m, "from")).into();
        let now = w
            .get("now")
            .and_then(Value::as_str)
            .unwrap_or(s(c, "now"))
            .to_string();
        let res = match settle_step(item, &cur, &signed, s(dev, "kind"), &now) {
            Settle::Settled(st) => {
                cur = st.clone();
                let mut ev = json!({"of": item["id"]});
                for (k, v) in st.as_object().unwrap() {
                    ev[k] = v.clone();
                }
                json!({"code": "settled", "event": ev, "relay": {"settled": true, "at": now}})
            }
            Settle::Already(v) => {
                json!({"code": if is_cmd {"already_decided"} else {"already_answered"},
                "settled": v})
            }
            Settle::Refused(r) => json!({"code": r}),
        };
        seen.insert(key, (content, res.clone()));
        out.push(res);
    }
    Value::Array(out)
}

/// One item's folded state (§12.4).
#[derive(Debug, Clone, PartialEq)]
pub struct Fold {
    pub value: String,
    pub where_: Option<String>,
    pub from_relay: bool,
}

impl Default for Fold {
    fn default() -> Self {
        Fold {
            value: "open".into(),
            where_: None,
            from_relay: false,
        }
    }
}

/// §12.4: may this event move the folded state? The relay only moves a value forward (never over a settled one);
/// the owner moves forward, confirms or overrides the relay's value, never back to open or read.
pub fn fold_moves(cur: &Fold, value: &str, by_relay: bool) -> bool {
    let forward = next_values(&cur.value).contains(&value);
    let owner_over = !by_relay && cur.from_relay && settled_or_run(value);
    forward || owner_over
}

/// The model of §12.4 (vectors `fold`).
pub fn ms_fold_relay(events: &[Value]) -> Value {
    let mut evs: Vec<&Value> = events.iter().collect();
    let rel = |e: &Value| e.get("relay").is_some_and(|r| !r.is_null());
    evs.sort_by_key(|e| (e["rev"].as_i64().unwrap_or(0), if rel(e) { 0 } else { 1 }));
    let revs: BTreeSet<i64> = evs.iter().filter_map(|e| e["rev"].as_i64()).collect();
    let gap = revs
        .iter()
        .next()
        .is_some_and(|f| revs.iter().enumerate().any(|(i, r)| *r != f + i as i64));
    let mut cur = Fold::default();
    let mut ignored = 0;
    for e in evs {
        let v = s(e, "value");
        if fold_moves(&cur, v, rel(e)) {
            cur = Fold {
                value: v.into(),
                where_: e["where"].as_str().map(str::to_string),
                from_relay: rel(e),
            };
        } else {
            ignored += 1;
        }
    }
    let words = |v: &str| match v {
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
    let mut label = words(&cur.value).to_string();
    if ["answered", "allowed", "refused"].contains(&cur.value.as_str()) {
        if let Some(w) = &cur.where_ {
            label = format!("{label} {}", where_words(w));
        }
    }
    if cur.from_relay {
        label.push_str(" · sent");
    }
    json!({"value": cur.value, "where": cur.where_, "from_relay": cur.from_relay, "ignored": ignored,
        "gap": gap, "label": label})
}

/// §12.4 view words for `where` (message-standard.md §6.2 plus `browser`).
pub fn where_words(w: &str) -> &'static str {
    match w {
        "browser" => "in the browser",
        other => crate::msgv2::where_words(other),
    }
}

/// §12.6: whose mark a read write moves, from the sign-in alone. `None` = refused.
pub fn ms_reader(m: &Value) -> Option<String> {
    let frm = s(m, "from");
    if is_device(frm) {
        return Some(format!("human:{frm}"));
    }
    if is_ws(frm) && s(&m["state"], "reader") == "human:workspace" {
        return Some(format!("{frm}/human:workspace"));
    }
    None
}

/// §12.6: one mark step: `moved` (grew), `kept` (not higher) or `refused_beyond_last`.
pub fn mark_step(cur: i64, upto: i64, last_seq: i64) -> &'static str {
    if upto > last_seq {
        "refused_beyond_last"
    } else if upto <= cur {
        "kept"
    } else {
        "moved"
    }
}

/// The model of §12.6 (vectors `read`).
pub fn ms_read_marks(c: &Value) -> Value {
    let mut marks: Map<String, Value> = c["marks"].as_object().cloned().unwrap_or_default();
    let mut out = vec![];
    for w in c["writes"].as_array().into_iter().flatten() {
        let m = &w["message"];
        let (frm, chat) = (s(m, "from"), s(m, "chat"));
        let upto = m["state"]["read_up_to"].as_i64().unwrap_or(0);
        let ch = c["chats"].get(chat).filter(|x| x.is_object());
        let conv = c["conversations"].get(chat).and_then(Value::as_str);
        let inside: Set = match (ch, conv) {
            (Some(ch), _) => members_of(ch),
            (None, Some(w)) => [w.to_string()].into_iter().collect(),
            _ => {
                out.push("refused_unknown_chat");
                continue;
            }
        };
        let ok = if is_device(frm) {
            let chk = ms_device_write(w, &c["devices"]);
            if chk != "ok" {
                out.push(chk);
                continue;
            }
            c["devices"][frm]["workspaces"].as_array().is_some_and(|a| {
                a.iter()
                    .filter_map(Value::as_str)
                    .any(|x| inside.contains(x))
            })
        } else {
            inside.contains(frm)
        };
        let reader = ms_reader(m);
        let (true, Some(reader)) = (ok, reader) else {
            out.push("refused_not_reader");
            continue;
        };
        let key = format!("{reader} {chat}");
        let cur = marks.get(&key).and_then(Value::as_i64).unwrap_or(0);
        let r = mark_step(cur, upto, c["last_seq"][chat].as_i64().unwrap_or(0));
        if r == "moved" {
            marks.insert(key, upto.into());
        }
        out.push(r);
    }
    json!({"results": out, "marks": marks})
}

/// §12.7 (D5): the envelope fields a subscriber event keeps.
const SUB_KEEP: [&str; 14] = [
    "schema",
    "id",
    "from",
    "to",
    "chat",
    "ticket",
    "reply_to",
    "created_at",
    "seq",
    "kind",
    "subtype",
    "summary",
    "via",
    "relay",
];

/// §12.7 (ORCH-5632): a text of a subscriber event never holds a file key (`#k=`) or an app view token (`apv_`),
/// in any spelling (`phone::holds_secret_mark`). A text to the person's own devices carries whole links (crypto.md,
/// ORCH-3539) and its first line is the summary. Every word (split at a space) with such a mark is cut at its first
/// `?`, `#` or `%`: a link keeps its address. A word that is no link up to there, or still holds a mark, reads
/// "link". A text without a mark stays as it is.
pub fn ms_sub_text(text: &str) -> String {
    use crate::phone::holds_secret_mark as marked;
    if !marked(text) {
        return text.to_string();
    }
    let word = |w: &str| -> String {
        if !marked(w) {
            return w.to_string();
        }
        let cut = &w[..w.find(['?', '#', '%']).unwrap_or(w.len())];
        if cut.contains("://") && !marked(cut) {
            cut.to_string()
        } else {
            "link".to_string()
        }
    };
    text.split(' ').map(word).collect::<Vec<_>>().join(" ")
}

/// A kept text field of a subscriber event (`ms_sub_text`); any other value as it is.
fn sub_text_value(v: &Value) -> Value {
    match v.as_str() {
        Some(t) => ms_sub_text(t).into(),
        None => v.clone(),
    }
}

/// The subscriber switch a message subtype needs (`None` = always shown).
fn sub_switch(subtype: &str) -> Option<&'static str> {
    match subtype {
        "update" | "receipt" => Some("updates"),
        "result" | "digest" => Some("results"),
        _ => None,
    }
}

/// §12.7 (D5): a subscriber event is the stored `orch.msg/2` item, reduced: ids, links, kind, subtype, summary,
/// `via` and `relay`; of state only the value line, the read mark, or the ticket's title and status. Never details,
/// attachments, options, a task, an answer's words, `by`, a grant or `body`, and never a file key or an app view
/// token in the summary or the title (`ms_sub_text`). `c` holds `message`, `receives` (the
/// subscriber's switches that are on), `workspace_name` and, for a `state` `item`, `of_kind` (the item's kind).
/// `Value::Null` = no event for this subscriber.
pub fn ms_sub_event(c: &Value) -> Value {
    let m = &c["message"];
    let on = |k: &str| {
        c["receives"]
            .as_array()
            .is_some_and(|a| a.iter().any(|x| x == k))
    };
    // only what a workspace sent to its person or to a chat
    if ms_cutover(m) != "ok" || !is_ws(s(m, "from")) || is_ws(s(m, "to")) {
        return Value::Null;
    }
    let mut out = Map::new();
    for k in SUB_KEEP {
        if let Some(v) = m.get(k) {
            let v = if k == "summary" {
                sub_text_value(v)
            } else {
                v.clone()
            };
            out.insert(k.into(), v);
        }
    }
    let (kind, sub) = (s(m, "kind"), s(m, "subtype"));
    let st = &m["state"];
    let pick = |keys: &[&str], from: &Value| -> Value {
        let mut o = Map::new();
        for k in keys {
            if let Some(v) = from.get(*k) {
                o.insert((*k).into(), v.clone());
            }
        }
        Value::Object(o)
    };
    match (kind, sub) {
        ("state", "ticket") => {
            if !on("updates") {
                return Value::Null;
            }
            let mut o = pick(&["rev", "at"], st);
            let mut light = pick(&["title", "status"], &st["ticket_view"]);
            if let Some(kept) = light.as_object_mut() {
                for v in kept.values_mut() {
                    *v = sub_text_value(v);
                }
            }
            o["ticket_view"] = light;
            out.insert("state".into(), o);
        }
        ("state", "item") => {
            if s(c, "of_kind") == "request" && !on("questions") {
                return Value::Null;
            }
            out.insert(
                "state".into(),
                pick(&["of", "value", "where", "rev", "at"], st),
            );
        }
        ("state", "read") => {
            out.insert("state".into(), pick(&["reader", "read_up_to", "at"], st));
        }
        ("state", _) => return Value::Null, // an Always (grant) is never told to another system
        ("request", _) if !on("questions") => return Value::Null,
        ("message", _) if sub_switch(sub).is_some_and(|k| !on(k)) => return Value::Null,
        _ => {}
    }
    json!({"id": m["id"], "workspace": {"id": m["from"], "name": c["workspace_name"]},
        "message": Value::Object(out)})
}
