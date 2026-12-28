//! ORCH-5191: the relay replays contracts/vectors/mcp-shared-v1.json over real connections (contracts/mcp-shared.md).
//! `refresh`, `door` and the workspace's half of `logs` are the workspace's (ORCH-5192).
mod common;
#[path = "common/shared_mcp.rs"]
mod shared_mcp;
use orch_relay::{mcpcall, mcptools};
use serde_json::{json, Value};
use shared_mcp::*;
use std::collections::HashMap;
use std::sync::atomic::Ordering::SeqCst;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::Semaphore;

const MCS: &str = "mcs_Ab3-Ab3-Ab3-Ab3-Ab3-Ab3-Ab3-Ab3-Ab3-Ab3-xyz";
const NO_CUSTOMER: &str = "delete_customer";

#[test]
fn header_values() {
    for c in vectors()["params"].as_array().unwrap() {
        let name = &c["name"];
        let Some(want) = c["headers"].as_object() else {
            assert!(mcptools::marks(&c["schema"]).is_none(), "{name}");
            continue;
        };
        let got = mcptools::params_of(&c["schema"], &c["arguments"]).unwrap();
        let got: HashMap<String, String> = got
            .iter()
            .map(|p| (p.header.clone(), mcptools::header_value(&p.text)))
            .collect();
        assert_eq!(json!(got), json!(want), "{name}");
        for (k, v) in &got {
            assert!(v.bytes().all(|b| (0x20..0x7f).contains(&b)), "{name} {k}");
        }
    }
}

#[test]
fn argument_hashes() {
    let v = vectors();
    let key = hex::decode(v["args_key"].as_str().unwrap()).unwrap();
    for c in v["args"].as_array().unwrap() {
        let s = |i: usize| c["of"][i].as_str().unwrap();
        let got = mcpcall::args_hash(&key, s(0), s(1), s(2), &c["of"][3]);
        assert_eq!(got, c["args"].as_str().unwrap(), "{}", c["name"]);
    }
}

/// Bring the relay into the state a vector starts from.
async fn given(c: &Case, g: &Value, holds: &Arc<Semaphore>) {
    let n = |k: &str| g[k].as_u64().unwrap_or(0);
    if g["not_ticked"].is_array() {
        c.tick(&c.a.id, false).await;
    }
    if g["stopped"] == true {
        c.turn(false).await;
    }
    if g["signed_out"] == true {
        c.sign_out().await;
    }
    if g["log_broken"] == true {
        c.sql("CREATE TRIGGER full BEFORE INSERT ON mcp_shared_log BEGIN SELECT RAISE(ABORT,'full'); END;");
    }
    for _ in 0..n("calls_this_minute") {
        let r = c.call(&c.a, None, NO_CUSTOMER, json!({})).go().await;
        assert_ne!(r.code(), Some("rate_limited"));
    }
    for _ in 0..n("messages_this_minute") {
        let ping = json!({"jsonrpc": "2.0", "id": 1, "method": "ping"});
        assert_eq!(c.send(&c.a, &[], &ping).go().await.status, 200);
    }
    let mut busy = vec![c.a.id.clone(); n("running_here") as usize];
    let mut who = vec![(c.a.id.clone(), c.a.token.clone())];
    if n("running_all") > n("running_here") {
        busy.clear();
        for i in 0..4 {
            let w = c.t.add_ws(&format!("W{i}")).await;
            c.tick(&w.id, true).await;
            busy.extend(vec![w.id.clone(); 4]);
            who.push((w.id, w.token));
        }
    }
    let many = busy.len();
    for id in busy {
        let token = who.iter().find(|w| w.0 == id).unwrap().1.clone();
        let mut held = ok("late");
        held.hold = Some(holds.clone());
        c.real.next.lock().unwrap().push_back(held);
        let w = common::Ws { id, token };
        let s = c.call(&w, None, "add_note", json!({"text": "x"}));
        tokio::spawn(async move { s.go().await });
    }
    c.settle("the calls run", |c| c.calls_up().len() == many)
        .await;
}

fn compare(name: &str, got: &Got, want: &Value) {
    assert_eq!(got.status, want["status"], "{name}: {}", got.text);
    if let Some(e) = want.get("error") {
        assert_eq!(&got.v["error"], e, "{name}");
        assert!(got.v["message"].is_string(), "{name}");
    }
    if let Some(h) = want["headers"].as_object() {
        for (k, v) in h {
            match k.as_str() {
                "mcp-session-id" => {
                    let id = &got.headers[k];
                    assert!(id.starts_with("mcs_") && id.len() == 47, "{name}");
                }
                _ => assert_eq!(&got.headers[k], v, "{name}"),
            }
        }
    }
    let Some(m) = want.get("message") else {
        return;
    };
    let (mut m, mut v) = (m.clone(), got.v.clone());
    // the relay makes the call id; the vector has a fixed one
    if m["result"]["_meta"][KEY]["call"].is_string() {
        let call = got.call().to_string();
        assert!(orch_relay::util::valid_id(&call, "mc_", 16), "{name}");
        assert_eq!(got.headers["x-orch-call"], call, "{name}");
        m["result"]["_meta"][KEY]["call"] = call.into();
    }
    // words of a protocol error are not in the vectors
    if m["error"].is_object() && m["error"]["message"].is_null() {
        let words = v["error"].as_object_mut().unwrap().remove("message");
        assert!(words.is_some(), "{name}");
    }
    assert_eq!(v, m, "{name}");
}

async fn one_message(name: &str, v: &Value, c: &Case, m: &Value) {
    let holds = Arc::new(Semaphore::new(0));
    if m["given"].is_object() {
        given(c, &m["given"], &holds).await;
    }
    let before = c.calls_up().len();
    let mut headers: Vec<(String, String)> = vec![];
    for (k, x) in m["headers"].as_object().unwrap() {
        let x = match (k.as_str(), x.as_str().unwrap()) {
            ("mcp-session-id", MCS) => c.session(&c.a).await,
            ("x-orch-workspace", _) => c.b.id.clone(),
            (_, x) => x.to_string(),
        };
        headers.push((k.clone(), x));
    }
    let headers: Vec<(&str, &str)> = headers
        .iter()
        .map(|(a, b)| (a.as_str(), b.as_str()))
        .collect();
    let mut raw = match m["raw"].as_str() {
        Some(r) => r.as_bytes().to_vec(),
        None => m["message"].to_string().into_bytes(),
    };
    if let Some(n) = m["size"].as_u64() {
        raw.resize(n as usize, b' ');
    }
    let mut s = c.send_raw(&c.a, &headers, raw);
    s.url = format!("{}{}", c.t.base, m["path"].as_str().unwrap());
    let r = s.request(m["http"].as_str().unwrap_or("POST")).send().await;
    let r = got(r.unwrap()).await;
    let up = c.calls_up().split_off(before);
    let want = &m["expect"];
    let team = v["team_token"].as_str().unwrap();
    assert!(!r.text.contains(team), "{name}");
    if want.get("up").is_none() {
        assert!(up.is_empty(), "{name}: it reached the server");
        compare(name, &r, want);
        return;
    }
    assert_eq!(
        (up.len(), r.short().as_str()),
        (1, "ok"),
        "{name}: {}",
        r.text
    );
    let mut h = up[0].headers.clone();
    for plumbing in ["host", "content-length"] {
        h.remove(plumbing);
    }
    assert_eq!(json!(h), want["up"]["headers"], "{name}");
    let mut body = up[0].body.clone();
    assert!(body["id"].is_string(), "{name}");
    body["id"] = "<relay>".into();
    assert_eq!(body, want["up"]["message"], "{name}");
    let all = format!("{h:?}{body}");
    let mine = [c.a.token.as_str(), c.a.id.as_str(), "mcs_", c.name.as_str()];
    let never = v["never_up"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x.as_str().unwrap());
    for x in never.chain(mine[..3].iter().copied()) {
        assert!(!all.contains(x), "{name}: {x} goes up");
    }
}

/// Eight at a time: each vector has a relay and a server of its own.
async fn each<F, Fut>(of: Vec<Value>, f: F)
where
    F: Fn(Value) -> Fut,
    Fut: std::future::Future<Output = ()> + Send + 'static,
{
    assert!(of.len() > 5);
    let (mut set, mut of) = (tokio::task::JoinSet::new(), of.into_iter());
    loop {
        while set.len() < 8 {
            let Some(v) = of.next() else { break };
            set.spawn(f(v));
        }
        match set.join_next().await {
            None => return,
            Some(r) => r.unwrap(),
        }
    }
}

fn list(k: &str) -> Vec<Value> {
    vectors()[k].as_array().unwrap().clone()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn messages() {
    each(list("messages"), |m| async move {
        let path = m["path"].as_str().unwrap();
        let server = if path.contains("/tasks") {
            "tasks"
        } else {
            "crm"
        };
        let c = Case::new(server).await;
        one_message(m["name"].as_str().unwrap(), &vectors(), &c, &m).await;
    })
    .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn answers() {
    each(list("answers"), |a| async move {
        let name = a["name"].as_str().unwrap().to_string();
        let older = a["kind"] == "older";
        let c = Case::new(if older { "tasks" } else { "crm" }).await;
        let s = &a["server"];
        let mut what = Do {
            status: s["status"].as_u64().unwrap_or(200) as u16,
            messages: s["messages"].as_array().cloned().unwrap_or_default(),
            bytes: s["bytes"].as_u64().unwrap_or(0) as usize,
            cut: s["cut"] == true,
            raw: s["raw"].as_str().map(str::to_string),
            ..Default::default()
        };
        if let Some(n) = s["values"].as_u64() {
            // the message, its result, the list and its numbers
            let numbers = vec![0; n as usize - 6];
            what.messages = vec![json!({"jsonrpc": "2.0", "id": "<relay>", "result": {"content": [], "structuredContent": numbers}})];
        }
        if s["seconds"].as_u64().unwrap_or(0) > 300 {
            c.limits(|l| l.call = Duration::from_millis(400));
            what.wait = Duration::from_secs(5);
        }
        c.real.away.store(s["not_connected"] == true, SeqCst);
        c.login.renews.store(a["renewal_works"] != false, SeqCst);
        let session = if older { Some(c.session(&c.a).await) } else { None };
        let (tool, args) = if older { ("add_task", json!({"text": "x"})) } else { ("add_note", json!({"text": "x"})) };
        let mut call = c.call(&c.a, session.as_deref(), tool, args.clone());
        if !older {
            let m = json!({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args,
                "_meta": {"io.modelcontextprotocol/protocolVersion": NEWER, "io.modelcontextprotocol/clientCapabilities": {}}}});
            let h = [("mcp-protocol-version", NEWER), ("mcp-method", "tools/call"), ("mcp-name", tool)];
            call = c.send(&c.a, &h, &m);
        }
        if a["renewed_seconds_ago"] == 5 {
            c.real.next.lock().unwrap().push_back(what.clone());
            assert_eq!(call.go().await.code(), Some("signin_renewed"), "{name}");
        }
        c.real.next.lock().unwrap().push_back(what);
        let r = call.go().await;
        // the vectors call every server crm
        let result = a["expect"]["result"].to_string().replace("crm", &c.name);
        let result: Value = serde_json::from_str(&result).unwrap();
        let want = json!({"status": 200, "message": {"jsonrpc": "2.0", "id": 1, "result": result}});
        compare(&name, &r, &want);
        for h in a["hidden"].as_array().unwrap() {
            assert!(!r.text.contains(h.as_str().unwrap()), "{name}");
        }
        let line = c.log().await[0].clone();
        assert_eq!(line["call"], r.call(), "{name}");
        assert_eq!(line["result"], a["expect"]["log"], "{name}: {line}");
        assert_eq!(line["code"].as_str(), r.code(), "{name}");
        // a call is never sent a second time
        let up = c.calls_up().len();
        let want = if a["renewed_seconds_ago"] == 5 { 2 } else { usize::from(s["not_connected"] != true) };
        assert_eq!(up, want, "{name}");
    })
    .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn streams() {
    for v in list("streams") {
        let name = v["name"].as_str().unwrap();
        let c = Case::new("crm").await;
        // 15 seconds become 200 ms
        let scaled = |s: u64| Duration::from_millis(s * 200 / 15);
        c.limits(|l| l.alive = scaled(15));
        let mut what = ok("x");
        what.wait = scaled(v["seconds"].as_u64().unwrap());
        c.real.next.lock().unwrap().push_back(what);
        let mut s = c.call(&c.a, None, "add_note", json!({}));
        s.headers.retain(|h| h.0 != "accept");
        s.headers
            .push(("accept".into(), v["accept"].as_str().unwrap().into()));
        let r = s.go().await;
        assert_eq!(
            (r.status, r.short().as_str()),
            (200, "ok"),
            "{name}: {}",
            r.text
        );
        assert_eq!(r.headers["cache-control"], "no-store");
        assert_eq!(r.headers["x-orch-call"], r.call(), "{name}");
        let Some(body) = v["body"].as_str() else {
            continue;
        };
        let want = body.replace(v["message"].as_str().unwrap(), &r.v.to_string());
        assert_eq!(
            r.text.replace(": waiting\n\n", ""),
            want.replace(": waiting\n\n", ""),
            "{name}"
        );
        let beats = |t: &str| t.matches(": waiting\n\n").count();
        let stream = v["accept"].as_str().unwrap().contains("event-stream");
        assert!(beats(&r.text) >= beats(body), "{name}: {}", r.text);
        assert_eq!(beats(&r.text) > 0, stream, "{name}");
        let kind = if stream {
            "text/event-stream"
        } else {
            "application/json"
        };
        assert_eq!(r.headers["content-type"], kind, "{name}");
        assert_eq!(
            r.headers.contains_key("x-accel-buffering"),
            stream,
            "{name}"
        );
    }
}

/// One started call of a story: where it waits, and its answer.
struct Started {
    task: tokio::task::JoinHandle<Got>,
    hold: Arc<Semaphore>,
}

async fn story(s: Value) {
    let name = s["name"].as_str().unwrap().to_string();
    let older = s["kind"] == "older";
    let mut c = Case::new(if older { "tasks" } else { "crm" }).await;
    if let Some(n) = s["most"].as_u64() {
        c.limits(|l| l.sessions = n as usize);
    }
    let steps = s["steps"].as_array().unwrap().clone();
    // a story about the first byte holds its calls on the way to the server, every other one at the server
    let on_the_way = steps.iter().any(|x| x["do"] == "first byte");
    let road = Arc::new(Semaphore::new(0));
    if on_the_way {
        *c.real.road.lock().unwrap() = Some(road.clone());
    }
    let tool = if older { "add_task" } else { "add_note" };
    let mut sessions: HashMap<String, String> = HashMap::new();
    let mut running: HashMap<String, Started> = HashMap::new();
    let (mut out, mut at) = (vec![], 0);
    for step in &steps {
        let get = |k: &str| step[k].as_str().unwrap_or("").to_string();
        let w = if step["ws"] == "ws_bbbbbbbbbb" {
            &c.b
        } else {
            &c.a
        };
        if let Some(t) = step["at"].as_u64() {
            // the wall clock runs too: up to an hour, half a minute less keeps "exactly an hour" within it on a busy machine
            let by = (t - at).saturating_sub(if t - at > 3600 { 0 } else { 30 });
            c.t.app.mcp_shared.calls.pass_time(Duration::from_secs(by));
            at = t;
        }
        let sid = sessions.get(&get("session")).cloned();
        match step["do"].as_str().unwrap() {
            "initialize" => {
                let r = c.connect(w).await;
                if let Some(id) = r.headers.get("mcp-session-id") {
                    sessions.insert(get("session"), id.clone());
                    out.push("200".into());
                } else {
                    out.push(r.short());
                }
            }
            "delete" => {
                let r = c.call(w, sid.as_deref(), tool, json!({})).request("DELETE");
                out.push(r.send().await.unwrap().status().as_u16().to_string());
            }
            "call" if step["call"].is_string() => {
                let hold = Arc::new(Semaphore::new(0));
                let mut what = ok("late");
                what.hold = Some(hold.clone());
                if steps.iter().any(|x| x["do"] == "server says 404") {
                    what.status = 404;
                    what.messages.clear();
                }
                c.real.next.lock().unwrap().push_back(what);
                let (dialled, up) = (c.real.dialled.load(SeqCst), c.calls_up().len());
                let s = c.call(w, sid.as_deref(), tool, json!({}));
                let task = tokio::spawn(async move { s.go().await });
                c.settle("the call is let in", |c| match on_the_way {
                    true => c.real.dialled.load(SeqCst) > dialled,
                    false => c.calls_up().len() > up,
                })
                .await;
                running.insert(get("call"), Started { task, hold });
                out.push("passed".into());
            }
            "call" => {
                let r = c.call(w, sid.as_deref(), tool, json!({})).go().await;
                let word = r.short();
                out.push(if word == "ok" { "passed".into() } else { word });
            }
            "answer" => {
                let s = running.remove(&get("call")).unwrap();
                s.hold.add_permits(1);
                out.push(s.task.await.unwrap().short());
            }
            "server says 404" => {
                running[&get("call")].hold.add_permits(1);
            }
            "first byte" => {
                let s = running.remove(&get("call")).unwrap();
                s.hold.add_permits(1);
                road.add_permits(1);
                let r = s.task.await.unwrap();
                let sent = r.code().is_none();
                // what was not sent says so, never "may have happened"
                assert!(
                    sent || ["not_shared", "signin_needed"].contains(&r.code().unwrap()),
                    "{name}: {r:?}"
                );
                out.push(if sent {
                    "sent".into()
                } else {
                    "not sent".into()
                });
            }
            "take away" => c.tick(&w.id, false).await,
            "tick" => c.tick(&w.id, true).await,
            "tick tools" => c.tick_tools(None).await,
            "link again" => {
                let at = format!("/admin/api/workspaces/{}/token", w.id);
                let (s, v) = c.t.admin_json("POST", &at, Some(json!({}))).await;
                assert_eq!(s, 200, "{v}");
                c.a.token = v["token"].as_str().unwrap().into();
            }
            "stop" => c.turn(false).await,
            "start" => c.turn(true).await,
            "sign out" => c.sign_out().await,
            "sign in" | "other account" => c.sign_in().await,
            "new address" => {
                let url = "https://other.crm.example/mcp";
                c.admin("PUT", "", json!({ "url": url })).await;
            }
            "restart" => {
                let app = &c.t.app;
                let again = orch_relay::state::App::new(app.cfg.clone(), app.key, c.t.push.clone())
                    .unwrap();
                *again.mcp_shared.dial.lock().unwrap() = Some(c.real.clone());
                let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
                c.t.base = format!("http://{}", l.local_addr().unwrap());
                let serve = axum::serve(l, orch_relay::api::router(again.clone()));
                tokio::spawn(async move { serve.await });
                c.t.app = again;
            }
            other => panic!("{name}: {other}"),
        }
    }
    assert_eq!(json!(out), s["expect"], "{name}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn stories() {
    each(list("stories"), story).await;
}

#[tokio::test]
async fn log_lines_fit_the_contract() {
    let p = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../contracts/mcp-shared.schema.json"
    );
    let all: Value = serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
    let line = json!({"$defs": all["$defs"], "$ref": "#/$defs/log_line"});
    let line = jsonschema::JSONSchema::compile(&line).unwrap();
    let c = Case::new("crm").await;
    c.limits(|l| l.calls = 4);
    c.call(&c.a, None, "add_note", json!({"text": "x"}))
        .go()
        .await;
    c.call(&c.a, None, "Rm -rf / of a helper", json!({}))
        .go()
        .await;
    c.real.next.lock().unwrap().push_back(Do {
        status: 502,
        ..Default::default()
    });
    c.call(&c.a, None, "add_note", json!({"text": "x"}))
        .go()
        .await;
    c.tick(&c.a.id, false).await;
    for _ in 0..4 {
        c.call(&c.a, None, "add_note", json!({"text": "x"}))
            .go()
            .await;
    }
    let log = c.log().await;
    for l in &log {
        let odd: Vec<String> = match line.validate(l) {
            Ok(()) => vec![],
            Err(e) => e.map(|e| e.to_string()).collect(),
        };
        assert!(odd.is_empty(), "{l}: {odd:?}");
    }
    let short = |l: &Value| {
        format!(
            "{} {} {} {} {}",
            l["server"], l["tool"], l["result"], l["code"], l["count"]
        )
    };
    let got: Vec<String> = log.iter().rev().map(short).collect();
    assert_eq!(
        got,
        [
            r#""crm" "add_note" "ok" null 1"#,
            r#""crm" "(not allowed)" "refused" "tool_off" 1"#,
            r#""crm" "add_note" "unknown" "maybe_done" 1"#,
            r#""(not shared)" "(not allowed)" "refused" "not_shared" 1"#,
            // a minute may turn in between: then there are two lines, and this says so
            r#""(not shared)" null "refused" "rate_limited" 3"#,
        ]
    );
    assert_eq!(log[4]["args"], log[2]["args"], "a repeated call shows");
}
