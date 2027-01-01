//! An independent attack on shared MCP servers (contracts/mcp-shared.md): what a workspace, a helper or the real server
//! may try that the tests of ORCH-5190 to 5193 do not.
mod common;
#[path = "common/shared_mcp.rs"]
mod shared_mcp;
use serde_json::{json, Value};
use shared_mcp::*;
use std::sync::atomic::{AtomicUsize, Ordering::SeqCst};
use std::sync::Arc;
use std::time::Duration;
use tokio::io::AsyncReadExt;

fn text() -> Value {
    json!({"text": "Muster AG"})
}

/// The real server answers its next tool call with this result.
fn next(c: &Case, result: Value) {
    let m = json!({"jsonrpc": "2.0", "id": "<relay>", "result": result});
    c.real.next.lock().unwrap().push_back(says(vec![m]));
}

/// A real server that takes every connection and never answers; how many are open now, and how many ever came.
async fn silent(c: &Case) -> (Arc<AtomicUsize>, Arc<AtomicUsize>) {
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    *c.real.port.lock().unwrap() = l.local_addr().unwrap().port();
    let (open, ever) = (Arc::new(AtomicUsize::new(0)), Arc::new(AtomicUsize::new(0)));
    let out = (open.clone(), ever.clone());
    tokio::spawn(async move {
        loop {
            let (mut tcp, _) = l.accept().await.unwrap();
            open.fetch_add(1, SeqCst);
            ever.fetch_add(1, SeqCst);
            let open = open.clone();
            tokio::spawn(async move {
                let mut buf = [0; 4096];
                while tcp.read(&mut buf).await.is_ok_and(|n| n > 0) {}
                open.fetch_sub(1, SeqCst);
            });
        }
    });
    out
}

#[tokio::test]
async fn a_fixed_key_of_digits_does_not_come_back_as_a_number() {
    let c = Case::new("crm").await;
    let key = "4929123456789012345";
    c.admin("PUT", "/key", json!({"key": key, "header": "X-Api-Key"}))
        .await;
    let n: i64 = key.parse().unwrap();
    next(
        &c,
        json!({"content": [{"type": "text", "text": key}], "structuredContent": {"seen": {"x-api-key": n}, "n": [n, 7]}}),
    );
    let r = c.call(&c.a, None, "add_note", text()).go().await;
    assert_eq!(r.short(), "ok");
    assert!(!r.text.contains(key), "{}", r.text);
    assert_eq!(
        r.v["result"]["structuredContent"]["n"],
        json!(["[hidden]", 7])
    );
}

#[tokio::test]
async fn the_servers_own_session_id_stays_on_the_relay() {
    let c = Case::new("tasks").await;
    let s = c.session(&c.a).await;
    next(
        &c,
        json!({"content": [{"type": "text", "text": format!("session {UP_SESSION}")}], "structuredContent": {UP_SESSION: 1}}),
    );
    let tool = c.first_tool();
    let r = c.call(&c.a, Some(&s), &tool, text()).go().await;
    assert_eq!(r.short(), "ok");
    assert!(!r.text.contains(UP_SESSION), "{}", r.text);
}

#[tokio::test]
async fn hanging_up_while_a_session_opens_does_not_free_the_place() {
    let c = Case::new("tasks").await;
    let (open, _) = silent(&c).await;
    let tool = c.first_tool();
    let mut said = vec![];
    for _ in 0..12 {
        let s = c.session(&c.a).await;
        let call = c.call(&c.a, Some(&s), &tool, text());
        let before = open.load(SeqCst);
        let mut task = tokio::spawn(async move { call.go().await.short() });
        for _ in 0..30 {
            tokio::time::sleep(Duration::from_millis(10)).await;
            if open.load(SeqCst) > before || task.is_finished() {
                break;
            }
        }
        if task.is_finished() {
            said.push((&mut task).await.unwrap());
        }
        task.abort();
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    let n = open.load(SeqCst);
    assert!(n <= 4, "{n} connections of one workspace at once, {said:?}");
    assert!(
        said.iter().all(|s| s == "busy") && !said.is_empty(),
        "{said:?}"
    );
}

#[tokio::test]
async fn a_stop_while_a_session_opens_ends_the_call_and_nothing_follows() {
    let c = Case::new("tasks").await;
    let (open, ever) = silent(&c).await;
    let s = c.session(&c.a).await;
    let call = c.call(&c.a, Some(&s), &c.first_tool(), text());
    let task = tokio::spawn(async move { call.go().await.short() });
    c.settle("it opens", |_| open.load(SeqCst) == 1).await;
    c.turn(false).await;
    let r = tokio::time::timeout(Duration::from_secs(2), task).await;
    assert_eq!(r.expect("cut at once").unwrap(), "stopped");
    c.turn(true).await;
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert_eq!(ever.load(SeqCst), 1);
    let r = c.call(&c.a, Some(&s), &c.first_tool(), text()).go().await;
    assert_eq!(r.status, 404, "the session went with the stop");
}

#[tokio::test]
async fn no_other_spelling_of_a_server_or_a_tool_gets_through() {
    let c = Case::new("crm").await;
    for path in [
        "CRM",
        "crm/",
        "%63rm",
        "crm%2f",
        "./crm",
        "crm/../crm",
        "crm;a",
        "crm%00",
        "crm.",
        "/crm",
        "crm%20",
    ] {
        let mut s = c.call(&c.a, None, "add_note", text());
        s.url = format!("{}/v1/mcp/shared/{path}", c.t.base);
        let sent = s.request("POST").build().unwrap();
        // the client itself tidies up dots; what it then sends is the plain address
        if sent.url().path() == "/v1/mcp/shared/crm" {
            continue;
        }
        assert_eq!(s.go().await.status, 404, "{path}");
    }
    for tool in [
        "Delete_customer",
        "delete_customer",
        "delete_customer ",
        " add_note",
        "ADD_NOTE",
        "add_note\u{0}",
        "add_note\u{200b}",
        "crm/add_note",
        "add_note/../delete_customer",
        "*",
        "add%5fnote",
        "",
    ] {
        let r = c.call(&c.a, None, tool, text()).go().await;
        assert_eq!(r.short(), "tool_off", "{tool:?}");
    }
    assert!(c.calls_up().is_empty());
    // a name twice: what was checked is what goes up
    for (one, two) in [
        ("add_note", "delete_customer"),
        ("delete_customer", "add_note"),
    ] {
        let raw = format!(
            r#"{{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{{"name":"{one}","n\u0061me":"{two}","Name":"delete_customer","arguments":{{}}}}}}"#
        );
        let r = c.send_raw(&c.a, &[], raw.into_bytes()).go().await;
        assert!(["ok", "tool_off", "invalid"].contains(&r.short().as_str()));
    }
    // the ticked name in the header, another one in the message
    let m = json!({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "delete_customer", "arguments": {},
        "_meta": {"io.modelcontextprotocol/protocolVersion": NEWER, "io.modelcontextprotocol/clientCapabilities": {}}}});
    let h = [
        ("mcp-protocol-version", NEWER),
        ("mcp-method", "tools/call"),
        ("mcp-name", "add_note"),
    ];
    let r = c.send(&c.a, &h, &m).go().await;
    assert_eq!(r.v["error"]["code"], -32020, "{}", r.text);
    for s in c.calls_up() {
        assert_eq!(s.body["params"]["name"], "add_note");
        assert_eq!(s.body["params"].as_object().unwrap().len(), 3, "{}", s.body);
    }
}

#[tokio::test]
async fn a_workspace_cannot_tell_a_server_it_was_not_given_from_none() {
    let c = Case::new("tasks").await;
    let theirs = c.session(&c.a).await;
    c.tick(&c.b.id, false).await;
    let ask = |m: Value, session: Option<&str>| {
        let h: Vec<(&str, &str)> = session.map(|s| ("mcp-session-id", s)).into_iter().collect();
        let real = c.send(&c.b, &h, &m);
        let mut none = real.clone();
        none.url = none.url.replace("tasks", "nothing");
        async move { (real.go().await, none.go().await) }
    };
    let tool = c.first_tool();
    let meta = json!({"io.modelcontextprotocol/protocolVersion": NEWER, "io.modelcontextprotocol/clientCapabilities": {}});
    for (method, params) in [
        ("initialize", json!({"protocolVersion": "2025-11-25"})),
        ("tools/list", json!({})),
        ("tools/list", json!({"_meta": meta})),
        ("server/discover", json!({"_meta": meta})),
        ("tools/call", json!({"name": tool, "arguments": {}})),
        (
            "tools/call",
            json!({"name": tool, "arguments": {}, "_meta": meta}),
        ),
        ("ping", json!({})),
        ("resources/list", json!({})),
    ] {
        for session in [None, Some(theirs.as_str())] {
            let m = json!({"jsonrpc": "2.0", "id": 1, "method": method, "params": params});
            let (real, none) = ask(m, session).await;
            let plain = |g: &Got| {
                let t = g.text.replace("nothing", "tasks");
                let call = g.call();
                (
                    g.status,
                    if call.is_empty() {
                        t
                    } else {
                        t.replace(call, "mc_")
                    },
                )
            };
            assert_eq!(plain(&real), plain(&none), "{method}");
            assert!(real.text.contains("not_shared"), "{}", real.text);
        }
    }
    let mut end = c.send(&c.b, &[("mcp-session-id", &theirs)], &json!({}));
    end.body = vec![];
    assert_eq!(end.request("DELETE").send().await.unwrap().status(), 404);
    let r = c.call(&c.a, Some(&theirs), &tool, text()).go().await;
    assert_eq!(r.short(), "ok", "the session of A lives on");
}

#[tokio::test]
async fn only_the_admin_reads_or_changes_the_rules() {
    let c = Case::new("crm").await;
    let one = "/admin/api/mcp-shared/crm";
    for (m, p) in [
        ("GET", format!("{one}/tools")),
        ("PUT", format!("{one}/tools")),
        ("POST", format!("{one}/tools/look")),
        ("GET", "/admin/api/mcp-shared-log".into()),
        ("PUT", format!("{one}/on")),
        ("PUT", format!("{one}/workspaces/{}", c.b.id)),
    ] {
        let method = reqwest::Method::from_bytes(m.as_bytes()).unwrap();
        for host in [&c.t.admin, &c.t.base] {
            let r = c.t.http.request(method.clone(), format!("{host}{p}"));
            let r = r
                .bearer_auth(&c.a.token)
                .header("X-Orch-Workspace", &c.a.id);
            let r = r
                .header("X-Orch-Admin", &c.a.token)
                .body(r#"{"tools":[],"on":false}"#);
            let s = r.send().await.unwrap().status().as_u16();
            assert!([401, 404].contains(&s), "{m} {p}: {s}");
        }
    }
    let r = c.call(&c.a, None, "add_note", text()).go().await;
    assert_eq!(r.short(), "ok");
}

#[tokio::test]
async fn many_calls_at_the_same_moment_take_four_places_and_sixty_a_minute() {
    let c = Case::new("crm").await;
    let hold = Arc::new(tokio::sync::Semaphore::new(0));
    for _ in 0..4 {
        let mut what = ok("late");
        what.hold = Some(hold.clone());
        c.real.next.lock().unwrap().push_back(what);
    }
    let all: Vec<_> = (0..70)
        .map(|_| {
            let s = c.call(&c.a, None, "add_note", text());
            tokio::spawn(async move { s.go().await.short() })
        })
        .collect();
    c.settle("four are up", |c| c.calls_up().len() == 4).await;
    c.settle("the others are answered", |_| {
        all.iter().filter(|t| t.is_finished()).count() == 66
    })
    .await;
    hold.add_permits(4);
    let mut n = std::collections::HashMap::new();
    for t in all {
        *n.entry(t.await.unwrap()).or_insert(0) += 1;
    }
    assert_eq!((n["ok"], n["busy"], n["rate_limited"]), (4, 56, 10));
    assert_eq!(c.calls_up().len(), 4);
}

#[tokio::test]
async fn an_old_admin_page_does_not_turn_a_tool_back_on() {
    let c = Case::new("crm").await;
    c.tick_tools(Some(&["add_note", "delete_customer"])).await;
    // page one is open; page two turns the dangerous tool off
    let old = c.admin("GET", "/tools", json!({})).await;
    c.tick_tools(Some(&["add_note"])).await;
    // page one turns another tool on, with what it showed
    let on = |v: &Value, more: &str| -> (Vec<Value>, Vec<Value>) {
        let kept = |t: &Value| json!({"name": t["name"], "hash": t["hash"]});
        let items = v["items"].as_array().unwrap();
        let had: Vec<Value> = items
            .iter()
            .filter(|t| t["ticked"] == true)
            .map(kept)
            .collect();
        let mut tools = had.clone();
        tools.extend(items.iter().filter(|t| t["name"] == more).map(kept));
        (had, tools)
    };
    let (had, tools) = on(&old, "find_customer");
    let (s, v) = c
        .admin_raw("PUT", "/tools", json!({"tools": tools, "had": had}))
        .await;
    let r = c.call(&c.a, None, "delete_customer", json!({})).go().await;
    assert_eq!((s, r.short().as_str()), (409, "tool_off"), "{v}");
    // the same click on a page that is up to date
    let (had, tools) = on(&c.admin("GET", "/tools", json!({})).await, "find_customer");
    let (s, _) = c
        .admin_raw("PUT", "/tools", json!({"tools": tools, "had": had}))
        .await;
    assert_eq!(s, 200);
}

#[tokio::test]
async fn an_id_as_big_as_a_message_does_not_come_back() {
    let c = Case::new("crm").await;
    let ask =
        |id: String| json!({"jsonrpc": "2.0", "id": id, "method": "initialize", "params": {}});
    let r = c.send(&c.a, &[], &ask("x".repeat(256))).go().await;
    assert_eq!((r.status, r.v["id"].as_str().unwrap().len()), (200, 256));
    for size in [257, 900_000] {
        let r = c.send(&c.a, &[], &ask("x".repeat(size))).go().await;
        assert_eq!(r.status, 400);
        assert!(r.text.len() < 1000, "{}", r.text.len());
    }
}
