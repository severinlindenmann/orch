//! Subscribers (relay-api.md "Subscribers"): scope isolation, token hash, rotate/revoke, kinds, answer, files, SSE
//! resume, rate limits, push signing, retries and the address guard.
mod common;
use common::*;
use orch_relay::subs_push::{self, Deliver, Outcome};
use serde_json::{json, Value};
use std::sync::{Arc, Mutex};

struct Sub {
    id: String,
    token: String,
    secret: Option<String>,
}

async fn add_sub(t: &T, body: Value) -> Sub {
    let (s, v) = t
        .admin_json("POST", "/admin/api/subscribers", Some(body))
        .await;
    assert_eq!(s, 201, "{v}");
    let token = v["token"].as_str().unwrap().to_string();
    assert_eq!(v["link"], format!("https://relay.test/v1/sub/{token}"));
    Sub {
        id: v["subscriber"]["id"].as_str().unwrap().into(),
        token,
        secret: v["push_secret"].as_str().map(String::from),
    }
}

async fn get(t: &T, path: &str) -> (u16, Value) {
    let r = t
        .http
        .get(format!("{}{path}", t.base))
        .send()
        .await
        .unwrap();
    let s = r.status().as_u16();
    (s, r.json().await.unwrap_or(Value::Null))
}

async fn events(t: &T, s: &Sub, q: &str) -> (u16, Value) {
    get(t, &format!("/v1/sub/{}/events{q}", s.token)).await
}

async fn update(t: &T, w: &Ws, kind: &str, text: &str) -> String {
    let id = mid();
    let m = json!({"schema": "orch.msg/1", "id": id, "from": w.id, "to": "phones", "type": "text",
        "created_at": "2026-11-06T09:41:00Z", "ticket": "t_7k3f9q", "key": "DM1-12",
        "body": {"text": text, "update": {"kind": kind, "title": "March export"}}});
    let (s, v) = t.call(w, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    id
}

async fn question(t: &T, w: &Ws) -> String {
    let id = mid();
    let m = json!({"schema": "orch.msg/1", "id": id, "from": w.id, "to": "phones", "type": "question",
        "created_at": "2026-11-06T09:41:00Z", "ticket": "t_7k3f9q", "key": "DM1-12",
        "body": {"question_id": "q1", "text": "Other or ask the bank?", "options": ["Other", "Ask the bank"]}});
    let (s, v) = t.call(w, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    id
}

fn ids(v: &Value) -> Vec<String> {
    v["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["id"].as_str().unwrap().to_string())
        .collect()
}

fn schema() -> jsonschema::JSONSchema {
    let p = format!(
        "{}/../contracts/subscriber-event.schema.json",
        env!("CARGO_MANIFEST_DIR")
    );
    let s: Value = serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
    jsonschema::JSONSchema::compile(&s).unwrap()
}

#[tokio::test]
async fn scope_by_workspace_and_group_is_read_at_call_time() {
    let t = start().await;
    let (a, b, c) = (
        t.add_ws("A").await,
        t.add_ws("B").await,
        t.add_ws("C").await,
    );
    let (_, g) = t
        .admin_json(
            "POST",
            "/admin/api/groups",
            Some(json!({"name": "Finance"})),
        )
        .await;
    let gid = g["id"].as_str().unwrap();
    t.admin_json(
        "PATCH",
        &format!("/admin/api/workspaces/{}", b.id),
        Some(json!({"group": gid})),
    )
    .await;
    let s = add_sub(
        &t,
        json!({"name": "Bot", "workspaces": [a.id], "groups": [gid]}),
    )
    .await;
    let ea = update(&t, &a, "result", "a done").await;
    let eb = update(&t, &b, "result", "b done").await;
    let _ec = update(&t, &c, "result", "c done").await;
    // workspace-to-workspace and to one phone never show
    t.rules(json!([rule(&a, &c, [true, false, false, false])]))
        .await;
    let (st, _) = t
        .send(
            &a,
            &c.id,
            "text",
            json!({"text": "private between workspaces"}),
        )
        .await;
    assert_eq!(st, 201);
    let (st, v) = events(&t, &s, "").await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(
        ids(&v),
        vec![ea.clone(), eb.clone()],
        "only A and the group member B, oldest first"
    );
    let sc = schema();
    for e in v["items"].as_array().unwrap() {
        assert!(sc.is_valid(e), "event matches the schema: {e}");
        assert_eq!(e["kind"], "result");
        assert_eq!(e["key"], "DM1-12");
    }
    // B leaves the group (group deleted): its events disappear at once, catch-up included
    t.admin_json("DELETE", &format!("/admin/api/groups/{gid}"), None)
        .await;
    assert_eq!(ids(&events(&t, &s, "").await.1), vec![ea]);
}

#[tokio::test]
async fn kinds_filter_and_history_before_creation_is_hidden() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let old = update(&t, &a, "result", "before the subscriber").await;
    // stored_at has a 1 s resolution: make the old one clearly older
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE messages SET stored_at=stored_at-10 WHERE id=?1",
            [&old],
        )
        .unwrap();
    let s = add_sub(&t, json!({"name": "Bot", "workspaces": [a.id]})).await;
    let _ack = update(&t, &a, "ack", "started").await;
    let res = update(&t, &a, "result", "done").await;
    let q = question(&t, &a).await;
    let (_, v) = events(&t, &s, "").await;
    assert_eq!(
        ids(&v),
        vec![res.clone(), q.clone()],
        "default kinds: results and questions"
    );
    let qe = &v["items"][1];
    assert_eq!(qe["type"], "question");
    assert_eq!(qe["question_id"], q);
    assert_eq!(qe["answerable"], false, "read-only by default");
    assert_eq!(qe["answered"], Value::Null);
    t.admin_json(
        "PATCH",
        &format!("/admin/api/subscribers/{}", s.id),
        Some(json!({"kinds": {"updates": true, "questions": false, "results": false}})),
    )
    .await;
    let (_, v) = events(&t, &s, "").await;
    assert_eq!(v["items"].as_array().unwrap().len(), 1);
    assert_eq!(v["items"][0]["kind"], "started");
}

#[tokio::test]
async fn paging_with_after_and_next() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let s = add_sub(&t, json!({"name": "Bot", "workspaces": [a.id]})).await;
    let mut all = vec![];
    for i in 0..5 {
        all.push(update(&t, &a, "result", &format!("r{i}")).await);
    }
    let (_, p1) = events(&t, &s, "?limit=2").await;
    assert_eq!(ids(&p1), all[..2]);
    let next = p1["next"].as_str().unwrap();
    let (_, p2) = events(&t, &s, &format!("?limit=2&after={next}")).await;
    assert_eq!(ids(&p2), all[2..4]);
    let (_, p3) = events(
        &t,
        &s,
        &format!("?limit=2&after={}", p2["next"].as_str().unwrap()),
    )
    .await;
    assert_eq!(ids(&p3), all[4..]);
    assert_eq!(p3["next"], Value::Null);
    // ORCH-3731: an event the relay does not keep (purged after 90 days) says to start over
    let (st, v) = events(&t, &s, "?after=m_nosuchmessage000").await;
    assert_eq!((st, v["error"].as_str()), (410, Some("start_over")), "{v}");
}

#[tokio::test]
async fn token_is_stored_hashed_and_rotate_and_remove_stop_it() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let s = add_sub(&t, json!({"name": "Bot", "workspaces": [a.id]})).await;
    assert!(s.token.starts_with("sub_") && s.token.len() == 4 + 43);
    let stored: String = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT token_hash FROM subscribers WHERE id=?1",
            [&s.id],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(stored, orch_relay::util::token_hash(&s.token));
    let (_, list) = t.admin_json("GET", "/admin/api/subscribers", None).await;
    assert!(
        !list.to_string().contains(&s.token),
        "the token is never listed"
    );
    // Bearer form with "-"
    let r = t
        .http
        .get(format!("{}/v1/sub/-/events", t.base))
        .bearer_auth(&s.token)
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    assert_eq!(get(&t, "/v1/sub/-/events").await.0, 401);
    assert_eq!(get(&t, "/v1/sub/sub_wrong/events").await.0, 401);
    // rotate: old stops, new works
    let (st, v) = t
        .admin_json(
            "POST",
            &format!("/admin/api/subscribers/{}/token", s.id),
            None,
        )
        .await;
    assert_eq!(st, 200);
    let new = Sub {
        id: s.id.clone(),
        token: v["token"].as_str().unwrap().into(),
        secret: None,
    };
    assert_eq!(events(&t, &s, "").await.0, 401);
    assert_eq!(events(&t, &new, "").await.0, 200);
    // remove: gone
    let (st, _) = t
        .admin_json("DELETE", &format!("/admin/api/subscribers/{}", s.id), None)
        .await;
    assert_eq!(st, 204);
    assert_eq!(events(&t, &new, "").await.0, 401);
    // admin routes need the admin header
    let r = t
        .http
        .get(format!("{}/admin/api/subscribers", t.admin))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
}

#[tokio::test]
async fn admin_input_is_checked() {
    let t = start().await;
    let a = t.add_ws("A").await;
    for (body, want) in [
        (json!({"name": "Bot"}), 422),
        (json!({"name": "", "workspaces": [a.id]}), 422),
        (json!({"name": "Bot", "workspaces": ["ws_nosuchwork"]}), 422),
        (json!({"name": "Bot", "groups": ["grp_nosuchgrp"]}), 422),
        (
            json!({"name": "Bot", "workspaces": [a.id], "push_url": "http://hooks.example.com/x"}),
            422,
        ),
        (
            json!({"name": "Bot", "workspaces": [a.id], "push_url": "https://127.0.0.1/x"}),
            422,
        ),
        (
            json!({"name": "Bot", "workspaces": [a.id], "push_url": "https://10.0.0.8/x"}),
            422,
        ),
        (
            json!({"name": "Bot", "workspaces": [a.id], "push_url": "https://u:p@hooks.example.com/"}),
            422,
        ),
        (
            json!({"name": "Bot", "workspaces": [a.id], "kinds": {"files": "yes"}}),
            422,
        ),
        (
            json!({"name": "Bot", "workspaces": [a.id], "kinds": {"questions": false}, "can_answer": true}),
            422,
        ),
    ] {
        let (s, v) = t
            .admin_json("POST", "/admin/api/subscribers", Some(body.clone()))
            .await;
        assert_eq!(s, want, "{body} -> {v}");
    }
}

#[tokio::test]
async fn answer_only_when_allowed_first_answer_wins() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let ro = add_sub(&t, json!({"name": "Reader", "workspaces": [a.id]})).await;
    let rw = add_sub(
        &t,
        json!({"name": "Night monitor", "workspaces": [a.id], "can_answer": true}),
    )
    .await;
    let other = t.add_ws("Other").await;
    let q = question(&t, &a).await;
    let q_other = question(&t, &other).await;
    let ans = |s: &Sub, qid: &str, text: &str| {
        let (t, url, body) = (
            &t,
            format!("/v1/sub/{}/answer", s.token),
            json!({"question_id": qid, "answer": text}),
        );
        async move {
            let r = t
                .http
                .post(format!("{}{url}", t.base))
                .json(&body)
                .send()
                .await
                .unwrap();
            let s = r.status().as_u16();
            (s, r.json::<Value>().await.unwrap_or(Value::Null))
        }
    };
    let (s, v) = ans(&ro, &q, "Other").await;
    assert_eq!((s, v["error"].as_str()), (403, Some("not_allowed")));
    assert_eq!(
        ans(&rw, &q_other, "Other").await.0,
        404,
        "outside its scope"
    );
    assert_eq!(ans(&rw, &q, "").await.0, 422);
    let (s, v) = ans(&rw, &q, "Other").await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(ans(&rw, &q, "Ask the bank").await.0, 409);
    // the workspace gets an answer from the subscriber, as that system
    let inbox = t.inbox(&a).await;
    let m = inbox.iter().find(|m| m["type"] == "answer").unwrap();
    assert_eq!(m["from"], rw.id);
    assert_eq!(m["reply_to"], q);
    assert_eq!(m["key"], "DM1-12");
    assert_eq!(m["body"]["question_id"], "q1");
    assert_eq!(m["body"]["answered_by"], "agent:Night monitor (system)");
    // a phone is too late now, and the readers see it answered
    let p = t.pair_phone(&[&a]).await;
    let (s, _) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/answer",
            Some(json!({"question_message_id": q, "answer": "x"})),
        )
        .await;
    assert_eq!(s, 409);
    let (_, v) = events(&t, &ro, "").await;
    let qe = v["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|e| e["id"] == q)
        .unwrap()
        .clone();
    assert_eq!(
        qe["answered"],
        json!({"answer": "Other", "answered_by": "Night monitor (system)"})
    );
    let ae = v["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|e| e["type"] == "answered")
        .unwrap()
        .clone();
    assert_eq!(
        (ae["question_id"].clone(), ae["answer"].clone()),
        (json!(q), json!("Other"))
    );
    assert!(schema().is_valid(&ae));
    // turning Questions off while it may answer is refused; a row that has it anyway cannot answer
    let (st, _) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/subscribers/{}", rw.id),
            Some(json!({"kinds": {"questions": false}})),
        )
        .await;
    assert_eq!(st, 422);
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE subscribers SET kinds='{\"results\":true}' WHERE id=?1",
            [&rw.id],
        )
        .unwrap();
    let q2 = question(&t, &a).await;
    let (s, v) = ans(&rw, &q2, "Other").await;
    assert_eq!(
        (s, v["error"].as_str()),
        (403, Some("not_allowed")),
        "no Questions, no answers"
    );
}

#[tokio::test]
async fn files_metadata_only_unless_downloads_allowed() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let r = t
        .http
        .post(format!("{}/v1/blobs", t.base))
        .header("X-Orch-Workspace", &a.id)
        .header("Authorization", format!("Bearer {}", a.token))
        .body(vec![9u8; 5])
        .send()
        .await
        .unwrap();
    let bid = r.json::<Value>().await.unwrap()["blob_id"]
        .as_str()
        .unwrap()
        .to_string();
    let no_files = add_sub(&t, json!({"name": "A", "workspaces": [a.id]})).await;
    let meta = add_sub(
        &t,
        json!({"name": "B", "workspaces": [a.id], "kinds": {"files": true}}),
    )
    .await;
    let dl = add_sub(
        &t,
        json!({"name": "C", "workspaces": [a.id], "kinds": {"files": true}, "can_download": true}),
    )
    .await;
    let view = json!({"title": "T", "status": "done", "running": false, "checklist": [{"text": "x", "done": true}],
        "done": 1, "total": 1, "history_tail": [{"at": "2026-11-06T09:00:00Z", "who": "Claude", "role": "agent", "text": "secret-ish history"}],
        "attachments": [{"kind": "file", "title": "r.csv", "blob_id": bid, "name": "r.csv", "size": 5, "at": "2026-11-06T09:39:00Z"},
                        {"kind": "pr", "title": "PR 1", "url": "https://github.com/a/b/pull/1", "at": "2026-11-06T09:39:00Z"},
                        {"kind": "link", "title": "Board", "url": "https://board.example/#/tickets/1", "at": "2026-11-06T09:39:00Z"},
                        {"kind": "html", "title": "Report", "url": "https://pub.example/f/AbCdEf12#k=AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8", "at": "2026-11-06T09:39:00Z"}]});
    let m = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": "phones", "type": "text",
        "created_at": "2026-11-06T09:41:00Z", "ticket": "t_7k3f9q",
        "body": {"text": "done", "update": {"kind": "result"}, "ticket_view": view}});
    assert_eq!(t.call(&a, "POST", "/v1/messages", Some(m)).await.0, 201);
    let tv = |v: &Value| v["items"][0]["ticket_view"].clone();
    let v0 = tv(&events(&t, &no_files, "").await.1);
    assert_eq!(v0["files"], json!([]));
    assert_eq!(v0["refs"][0]["url"], "https://github.com/a/b/pull/1");
    assert_eq!(
        v0["refs"][1]["url"], "https://board.example/#/tickets/1",
        "other # parts stay"
    );
    assert_eq!(
        v0["refs"][2]["url"], "https://pub.example/f/AbCdEf12",
        "a shared file's key never reaches a subscriber"
    );
    assert!(v0.get("history_tail").is_none() && v0.get("checklist").is_none());
    assert!(!v0.to_string().contains("secret-ish"));
    let v1 = tv(&events(&t, &meta, "").await.1);
    assert_eq!(
        v1["files"],
        json!([{"name": "r.csv", "size": 5, "blob_id": bid}])
    );
    assert_eq!(
        get(&t, &format!("/v1/sub/{}/files/{bid}", no_files.token))
            .await
            .0,
        404
    );
    assert_eq!(
        get(&t, &format!("/v1/sub/{}/files/{bid}", meta.token))
            .await
            .0,
        404,
        "metadata only"
    );
    let r = t
        .http
        .get(format!("{}/v1/sub/{}/files/{bid}", t.base, dl.token))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    assert_eq!(r.headers()["x-content-type-options"], "nosniff");
    assert_eq!(r.headers()["content-disposition"], "attachment");
    assert_eq!(r.bytes().await.unwrap().to_vec(), vec![9u8; 5]);
    assert_eq!(
        get(&t, &format!("/v1/sub/{}/files/../../master.key", dl.token))
            .await
            .0,
        404
    );
}

#[tokio::test]
async fn file_download_follows_the_current_kinds_of_the_referencing_event() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let blob = |n: u8| {
        let (t, a) = (&t, &a);
        async move {
            let r = t
                .http
                .post(format!("{}/v1/blobs", t.base))
                .header("X-Orch-Workspace", &a.id)
                .header("Authorization", format!("Bearer {}", a.token))
                .body(vec![n; 3])
                .send()
                .await
                .unwrap();
            r.json::<Value>().await.unwrap()["blob_id"]
                .as_str()
                .unwrap()
                .to_string()
        }
    };
    let (note_blob, result_blob) = (blob(1).await, blob(2).await);
    let sub = add_sub(
        &t,
        json!({"name": "C", "workspaces": [a.id], "kinds": {"updates": false, "results": true, "files": true}, "can_download": true}),
    )
    .await;
    for (kind, bid) in [("note", &note_blob), ("result", &result_blob)] {
        let view = json!({"title": "T", "status": "done", "running": false, "checklist": [], "done": 0, "total": 0,
            "history_tail": [], "attachments": [{"kind": "file", "title": "f", "blob_id": bid, "name": "f", "size": 3, "at": "2026-11-06T09:39:00Z"}]});
        let m = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": "phones", "type": "text",
            "created_at": "2026-11-06T09:41:00Z", "ticket": "t_7k3f9q",
            "body": {"text": "x", "update": {"kind": kind}, "ticket_view": view}});
        assert_eq!(t.call(&a, "POST", "/v1/messages", Some(m)).await.0, 201);
    }
    let dl = |bid: String| {
        let (t, tok) = (&t, sub.token.clone());
        async move { get(t, &format!("/v1/sub/{tok}/files/{bid}")).await.0 }
    };
    assert_eq!(dl(note_blob.clone()).await, 404, "hidden Updates event");
    assert_eq!(dl(result_blob.clone()).await, 200, "visible Results event");
    let set_updates = |on: bool| {
        let (t, id) = (&t, sub.id.clone());
        async move {
            let (s, v) = t
                .admin_json(
                    "PATCH",
                    &format!("/admin/api/subscribers/{id}"),
                    Some(json!({"kinds": {"updates": on, "results": true, "files": true}})),
                )
                .await;
            assert_eq!(s, 200, "{v}");
        }
    };
    set_updates(true).await;
    assert_eq!(dl(note_blob.clone()).await, 200, "Updates now on");
    set_updates(false).await;
    assert_eq!(dl(note_blob.clone()).await, 404, "Updates off again");
    assert_eq!(dl(result_blob).await, 200);
}

#[tokio::test]
async fn rate_limit_60_a_minute() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let s = add_sub(&t, json!({"name": "Bot", "workspaces": [a.id]})).await;
    for _ in 0..60 {
        assert_eq!(events(&t, &s, "").await.0, 200);
    }
    let (st, v) = events(&t, &s, "").await;
    assert_eq!((st, v["error"].as_str()), (429, Some("rate_limited")));
}

/// Reads Server-Sent Events frames from a response.
struct SseReader {
    s: std::pin::Pin<
        Box<dyn futures_util::Stream<Item = reqwest::Result<axum::body::Bytes>> + Send>,
    >,
    buf: String,
}

impl SseReader {
    fn new(r: reqwest::Response) -> Self {
        SseReader {
            s: Box::pin(r.bytes_stream()),
            buf: String::new(),
        }
    }

    /// The next `n` events as (id, event, data).
    async fn take(&mut self, n: usize) -> Vec<(String, String, Value)> {
        use futures_util::StreamExt;
        let mut out = vec![];
        while out.len() < n {
            while let Some(i) = self.buf.find("\n\n") {
                let frame: String = self.buf.drain(..i + 2).collect();
                let (mut id, mut ev, mut data) = (String::new(), String::new(), String::new());
                for l in frame.lines() {
                    if let Some(x) = l.strip_prefix("id:") {
                        id = x.trim_start().to_string();
                    } else if let Some(x) = l.strip_prefix("event:") {
                        ev = x.trim_start().to_string();
                    } else if let Some(x) = l.strip_prefix("data:") {
                        data.push_str(x.trim_start());
                    }
                }
                if !id.is_empty() {
                    out.push((id, ev, serde_json::from_str(&data).unwrap()));
                }
            }
            if out.len() >= n {
                break;
            }
            let chunk = tokio::time::timeout(std::time::Duration::from_secs(5), self.s.next())
                .await
                .expect("an event within 5 s")
                .expect("the stream is open")
                .unwrap();
            self.buf.push_str(&String::from_utf8_lossy(&chunk));
        }
        out
    }

    /// True when the relay ends the stream within 5 s.
    async fn ends(&mut self) -> bool {
        use futures_util::StreamExt;
        tokio::time::timeout(std::time::Duration::from_secs(5), async {
            while let Some(x) = self.s.next().await {
                if x.is_err() {
                    break;
                }
            }
        })
        .await
        .is_ok()
    }
}

#[tokio::test]
async fn stream_live_and_resume_with_last_event_id_and_two_stream_cap() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let s = add_sub(
        &t,
        json!({"name": "Bot", "workspaces": [a.id], "kinds": {"updates": true}}),
    )
    .await;
    let first = update(&t, &a, "result", "one").await;
    let url = format!("{}/v1/sub/{}/stream", t.base, s.token);
    // without Last-Event-ID: only new events
    let r = t.http.get(&url).send().await.unwrap();
    assert_eq!(r.status(), 200);
    assert!(r.headers()["content-type"]
        .to_str()
        .unwrap()
        .starts_with("text/event-stream"));
    let mut live = SseReader::new(r);
    let second = update(&t, &a, "note", "two").await;
    let got = live.take(1).await;
    assert_eq!(
        (got[0].0.clone(), got[0].1.clone()),
        (second.clone(), "update".to_string())
    );
    assert_eq!(got[0].2["text"], "two");
    assert!(schema().is_valid(&got[0].2));
    // resume after the first (Bearer form): replays the second, then stays live
    let r = t
        .http
        .get(format!("{}/v1/sub/-/stream", t.base))
        .bearer_auth(&s.token)
        .header("Last-Event-ID", &first)
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let mut resumed = SseReader::new(r);
    // two are open: a third is refused
    let (st, v) = get(&t, &format!("/v1/sub/{}/stream", s.token)).await;
    assert_eq!((st, v["error"].as_str()), (429, Some("too_many_streams")));
    let (_, card) = t.admin_json("GET", "/admin/api/subscribers", None).await;
    assert_eq!(card["items"][0]["streams"], 2);
    let third = update(&t, &a, "result", "three").await;
    let got = resumed.take(2).await;
    assert_eq!(
        vec![got[0].0.clone(), got[1].0.clone()],
        vec![second, third.clone()]
    );
    assert_eq!(live.take(1).await[0].0, third);
    // an unknown Last-Event-ID is refused before the stream opens: start over (ORCH-3731)
    let r = t
        .http
        .get(&url)
        .header("Last-Event-ID", "m_nosuchmessage000")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 410);
    // rotating the link closes the open streams
    t.admin_json(
        "POST",
        &format!("/admin/api/subscribers/{}/token", s.id),
        None,
    )
    .await;
    assert!(live.ends().await, "the stream ends after rotate");
    assert!(resumed.ends().await);
}

// ---------- push ----------

/// (url, headers, body) of one POST.
type Got = (String, Vec<(String, String)>, Vec<u8>);

#[derive(Default)]
struct FakeReceiver {
    got: Mutex<Vec<Got>>,
    status: Mutex<u16>,
}

#[async_trait::async_trait]
impl Deliver for FakeReceiver {
    async fn post(
        &self,
        url: &str,
        headers: Vec<(&'static str, String)>,
        body: Vec<u8>,
    ) -> Outcome {
        self.got.lock().unwrap().push((
            url.to_string(),
            headers
                .into_iter()
                .map(|(k, v)| (k.to_string(), v))
                .collect(),
            body,
        ));
        Outcome {
            status: Some(*self.status.lock().unwrap()),
            detail: String::new(),
        }
    }
}

fn header<'a>(h: &'a [(String, String)], k: &str) -> &'a str {
    &h.iter().find(|(n, _)| n == k).unwrap().1
}

#[tokio::test]
async fn push_signs_retries_with_backoff_and_stops_after_the_last_retry() {
    let t = start().await;
    let recv = Arc::new(FakeReceiver::default());
    *recv.status.lock().unwrap() = 200;
    t.app.subs.set_deliver(recv.clone());
    let a = t.add_ws("A").await;
    let before = update(&t, &a, "result", "before push").await;
    let s = add_sub(
        &t,
        json!({"name": "Hook", "workspaces": [a.id], "push_url": "https://hooks.example.com/orch"}),
    )
    .await;
    let secret = s.secret.clone().unwrap();
    assert!(secret.starts_with("whsec_") && secret.len() == 6 + 43);
    let e1 = update(&t, &a, "result", "one").await;
    subs_push::tick(&t.app).await;
    {
        let got = recv.got.lock().unwrap();
        assert_eq!(got.len(), 1, "only events after push was turned on");
        let (url, h, body) = &got[0];
        assert_eq!(url, "https://hooks.example.com/orch");
        assert_eq!(header(h, "x-orch-event-id"), e1);
        let ts: i64 = header(h, "x-orch-timestamp").parse().unwrap();
        assert_eq!(
            header(h, "x-orch-signature"),
            subs_push::sign(&secret, ts, body)
        );
        let v: Value = serde_json::from_slice(body).unwrap();
        assert_eq!(v["id"], e1);
        assert_ne!(v["id"], before);
    }
    // failures: retry after 1 min, 5 min, 30 min, 2 h, 6 h, then failing
    *recv.status.lock().unwrap() = 502;
    let e2 = update(&t, &a, "result", "two").await;
    let state =
        |t: &T| {
            t.app
            .db
            .lock()
            .unwrap()
            .query_row(
                "SELECT push_state,push_fails,push_next_at-strftime('%s','now') FROM subscribers",
                [],
                |r| Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?, r.get::<_, Option<i64>>(2)?)),
            )
            .unwrap()
        };
    for (i, wait) in subs_push::BACKOFF.iter().enumerate() {
        subs_push::tick(&t.app).await;
        let (st, fails, next) = state(&t);
        assert_eq!((st.as_str(), fails), ("retrying", i as i64 + 1));
        assert!(
            (next.unwrap() - wait).abs() <= 2,
            "wait {wait}, got {next:?}"
        );
        // not due yet: nothing is sent
        let n = recv.got.lock().unwrap().len();
        subs_push::tick(&t.app).await;
        assert_eq!(recv.got.lock().unwrap().len(), n);
        t.app
            .db
            .lock()
            .unwrap()
            .execute("UPDATE subscribers SET push_next_at=0", [])
            .unwrap();
    }
    subs_push::tick(&t.app).await;
    assert_eq!(state(&t).0, "failing");
    let n = recv.got.lock().unwrap().len();
    assert_eq!(n, 1 + 6, "1 ok + the first try and 5 retries");
    subs_push::tick(&t.app).await;
    assert_eq!(recv.got.lock().unwrap().len(), n, "failing: no more tries");
    // the log shows it; pull still works
    let (_, log) = t
        .admin_json(
            "GET",
            &format!("/admin/api/subscribers/{}/log?failed=1", s.id),
            None,
        )
        .await;
    assert!(
        log["items"][0]["result"]
            .as_str()
            .unwrap()
            .contains("stopped"),
        "{log}"
    );
    assert_eq!(log["items"][0]["event"], "DM1-12 result");
    assert!(ids(&events(&t, &s, "").await.1).contains(&e2));
    // Try again now: delivered, back to ok
    *recv.status.lock().unwrap() = 204;
    let (st, v) = t
        .admin_json(
            "POST",
            &format!("/admin/api/subscribers/{}/push/retry", s.id),
            None,
        )
        .await;
    assert_eq!((st, v["push"]["state"].as_str()), (200, Some("ok")));
    subs_push::tick(&t.app).await;
    let last = recv.got.lock().unwrap().last().unwrap().1.clone();
    assert_eq!(header(&last, "x-orch-event-id"), e2);
    let (_, list) = t.admin_json("GET", "/admin/api/subscribers", None).await;
    assert_eq!(list["items"][0]["push"]["state"], "ok");
    assert!(list["items"][0]["push"]["last_ok_at"].is_string());
}

#[tokio::test]
async fn push_test_event_and_turning_push_on_later() {
    let t = start().await;
    let recv = Arc::new(FakeReceiver::default());
    *recv.status.lock().unwrap() = 200;
    t.app.subs.set_deliver(recv.clone());
    let a = t.add_ws("A").await;
    let s = add_sub(&t, json!({"name": "Hook", "workspaces": [a.id]})).await;
    assert!(s.secret.is_none());
    let (st, _) = t
        .admin_json(
            "POST",
            &format!("/admin/api/subscribers/{}/push/test", s.id),
            None,
        )
        .await;
    assert_eq!(st, 422, "push is off");
    let _old = update(&t, &a, "result", "before").await;
    let (st, v) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/subscribers/{}", s.id),
            Some(json!({"push_url": "https://hooks.example.com/a"})),
        )
        .await;
    assert_eq!(st, 200, "{v}");
    let secret = v["push_secret"].as_str().unwrap().to_string();
    let (st, v) = t
        .admin_json(
            "POST",
            &format!("/admin/api/subscribers/{}/push/test", s.id),
            None,
        )
        .await;
    assert_eq!(
        (st, v["ok"].as_bool(), v["status"].as_u64()),
        (200, Some(true), Some(200))
    );
    {
        let got = recv.got.lock().unwrap();
        let (_, h, body) = got.last().unwrap();
        let ev: Value = serde_json::from_slice(body).unwrap();
        assert_eq!(ev["type"], "test");
        assert!(schema().is_valid(&ev));
        let ts: i64 = header(h, "x-orch-timestamp").parse().unwrap();
        assert_eq!(
            header(h, "x-orch-signature"),
            subs_push::sign(&secret, ts, body)
        );
    }
    subs_push::tick(&t.app).await;
    assert_eq!(
        recv.got.lock().unwrap().len(),
        1,
        "older events are not pushed"
    );
    // same URL again: the secret stays (no new one shown)
    let (_, v) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/subscribers/{}", s.id),
            Some(json!({"push_url": "https://hooks.example.com/a"})),
        )
        .await;
    assert_eq!(v["push_secret"], Value::Null);
    // off: nothing more is pushed
    t.admin_json(
        "PATCH",
        &format!("/admin/api/subscribers/{}", s.id),
        Some(json!({"push_url": null})),
    )
    .await;
    update(&t, &a, "result", "after off").await;
    subs_push::tick(&t.app).await;
    assert_eq!(recv.got.lock().unwrap().len(), 1);
}

#[test]
fn signature_vectors_match_the_contract() {
    let p = format!(
        "{}/../contracts/vectors/subscriber-v1.json",
        env!("CARGO_MANIFEST_DIR")
    );
    let v: Value = serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
    let sc = schema();
    for e in v["valid_events"].as_array().unwrap() {
        assert!(sc.is_valid(e), "{e}");
    }
    for c in v["invalid_events"].as_array().unwrap() {
        assert!(!sc.is_valid(&c["event"]), "{}", c["name"]);
    }
    for c in v["signatures"].as_array().unwrap() {
        let got = subs_push::sign(
            c["secret"].as_str().unwrap(),
            c["timestamp"].as_i64().unwrap(),
            c["body"].as_str().unwrap().as_bytes(),
        );
        assert_eq!(got, c["signature"].as_str().unwrap(), "{}", c["name"]);
    }
}

// ---------- a stalled reader: token and scope are checked again right before each event ----------

fn token_hash_of(t: &T, id: &str) -> String {
    let c = t.app.db.lock().unwrap();
    orch_relay::subs::load(&c, id).unwrap().unwrap().token_hash
}

fn max_seq(t: &T) -> i64 {
    t.app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COALESCE(MAX(seq),0) FROM messages", [], |r| {
            r.get(0)
        })
        .unwrap()
}

/// Every event the stream gives until it waits (300 ms without one) or ends; true when it ended.
async fn drain(
    s: &mut std::pin::Pin<Box<dyn futures_util::Stream<Item = Value> + Send>>,
) -> (Vec<Value>, bool) {
    use futures_util::StreamExt;
    let mut out = vec![];
    loop {
        match tokio::time::timeout(std::time::Duration::from_millis(300), s.next()).await {
            Ok(Some(e)) => out.push(e),
            Ok(None) => return (out, true),
            Err(_) => return (out, false),
        }
    }
}

#[tokio::test]
async fn stalled_stream_gets_nothing_after_a_token_rotate() {
    use futures_util::StreamExt;
    let t = start().await;
    let a = t.add_ws("A").await;
    let s = add_sub(
        &t,
        json!({"name": "Bot", "workspaces": [a.id], "kinds": {"updates": true}}),
    )
    .await;
    let mut live: std::pin::Pin<Box<dyn futures_util::Stream<Item = Value> + Send>> =
        Box::pin(orch_relay::subs::live_events(
            t.app.clone(),
            s.id.clone(),
            token_hash_of(&t, &s.id),
            max_seq(&t),
        ));
    // 40 events wait while the reader takes only the first, then stalls
    let mut sent = vec![];
    for i in 0..40 {
        sent.push(update(&t, &a, "note", &format!("n{i}")).await);
    }
    let first = live.next().await.unwrap();
    assert_eq!(first["id"], sent[0]);
    // the stalled reader gives the relay time to queue whatever it would queue
    tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    t.admin_json(
        "POST",
        &format!("/admin/api/subscribers/{}/token", s.id),
        None,
    )
    .await;
    update(&t, &a, "note", "after rotate").await;
    let (rest, ended) = drain(&mut live).await;
    assert!(
        rest.is_empty(),
        "nothing after the rotate, got {}",
        rest.len()
    );
    assert!(ended, "a rotated token ends the stream");
}

#[tokio::test]
async fn stalled_stream_drops_queued_events_the_new_scope_leaves_out() {
    use futures_util::StreamExt;
    let t = start().await;
    let a = t.add_ws("A").await;
    let b = t.add_ws("B").await;
    let s = add_sub(
        &t,
        json!({"name": "Bot", "workspaces": [a.id, b.id], "kinds": {"updates": true, "results": true}}),
    )
    .await;
    let mut live: std::pin::Pin<Box<dyn futures_util::Stream<Item = Value> + Send>> =
        Box::pin(orch_relay::subs::live_events(
            t.app.clone(),
            s.id.clone(),
            token_hash_of(&t, &s.id),
            max_seq(&t),
        ));
    for i in 0..20 {
        update(&t, &a, "note", &format!("a{i}")).await;
        update(&t, &b, "note", &format!("b{i}")).await;
        update(&t, &a, "result", &format!("ar{i}")).await;
    }
    let first = live.next().await.unwrap();
    assert_eq!(first["text"], "a0");
    tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    // narrow: only workspace A, and no results
    let (st, v) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/subscribers/{}", s.id),
            Some(json!({"workspaces": [a.id], "kinds": {"updates": true, "results": false}})),
        )
        .await;
    assert_eq!(st, 200, "{v}");
    let (rest, ended) = drain(&mut live).await;
    assert!(!ended, "a scope edit keeps the stream open");
    assert!(
        rest.iter()
            .all(|e| e["workspace"]["id"] == a.id.as_str() && e["kind"] == "note"),
        "only notes of A after the edit: {rest:?}"
    );
    assert_eq!(rest.len(), 19, "a1..a19");
}

/// A receiver that narrows the subscriber to workspace `keep` during the first delivery.
struct NarrowOnFirst {
    app: orch_relay::state::AppState,
    sub: String,
    keep: String,
    got: Mutex<Vec<Value>>,
}

#[async_trait::async_trait]
impl Deliver for NarrowOnFirst {
    async fn post(&self, _: &str, _: Vec<(&'static str, String)>, body: Vec<u8>) -> Outcome {
        let mut got = self.got.lock().unwrap();
        if got.is_empty() {
            self.app
                .db
                .lock()
                .unwrap()
                .execute(
                    "UPDATE subscribers SET workspaces=?2 WHERE id=?1",
                    rusqlite::params![self.sub, json!([self.keep]).to_string()],
                )
                .unwrap();
        }
        got.push(serde_json::from_slice(&body).unwrap());
        Outcome {
            status: Some(200),
            detail: String::new(),
        }
    }
}

#[tokio::test]
async fn push_checks_the_scope_again_before_each_delivery() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let b = t.add_ws("B").await;
    let s = add_sub(
        &t,
        json!({"name": "Hook", "workspaces": [a.id, b.id], "push_url": "https://hooks.example.com/orch"}),
    )
    .await;
    let recv = Arc::new(NarrowOnFirst {
        app: t.app.clone(),
        sub: s.id.clone(),
        keep: a.id.clone(),
        got: Mutex::default(),
    });
    t.app.subs.set_deliver(recv.clone());
    for i in 0..5 {
        update(&t, &a, "result", &format!("a{i}")).await;
        update(&t, &b, "result", &format!("b{i}")).await;
    }
    subs_push::tick(&t.app).await;
    let got = recv.got.lock().unwrap();
    let texts: Vec<&str> = got.iter().map(|e| e["text"].as_str().unwrap()).collect();
    assert_eq!(texts, vec!["a0", "a1", "a2", "a3", "a4"]);
}

#[tokio::test]
async fn a_question_the_workspace_closes_is_a_closed_event_and_no_longer_answerable() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let s = add_sub(
        &t,
        json!({"name": "Night monitor", "workspaces": [a.id], "can_answer": true}),
    )
    .await;
    let u = add_sub(
        &t,
        json!({"name": "Updates only", "workspaces": [a.id], "kinds": {"questions": false}}),
    )
    .await;
    let q = question(&t, &a).await;
    let m = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": "phones", "type": "text",
        "created_at": "2026-11-06T09:45:00Z", "ticket": "t_7k3f9q", "key": "DM1-12", "reply_to": q,
        "body": {"text": "Taken back: Answered in orch", "taken_back": {"reason": "Answered in orch"}}});
    let (st, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(st, 201, "{v}");
    let (st, v) = events(&t, &s, "").await;
    assert_eq!(st, 200, "{v}");
    let items = v["items"].as_array().unwrap();
    let qe = items.iter().find(|e| e["type"] == "question").unwrap();
    assert_eq!(qe["answerable"], false, "{qe}");
    let ce = items.iter().find(|e| e["type"] == "closed").unwrap();
    assert_eq!(ce["question_id"], q.as_str());
    assert_eq!(ce["reason"], "Answered in orch");
    assert!(
        !items.iter().any(|e| e["type"] == "text"),
        "the close is not also a text: {v}"
    );
    let sc = schema();
    assert!(sc.is_valid(ce), "{ce}");
    // Without Questions the close is left out, like the question itself.
    let (_, v) = events(&t, &u, "").await;
    assert!(
        !v["items"]
            .as_array()
            .unwrap()
            .iter()
            .any(|e| e["type"] == "closed"),
        "{v}"
    );
}

#[tokio::test]
async fn a_closed_event_never_names_a_question_from_before_the_subscriber() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let old = question(&t, &a).await;
    // stored_at has a 1 s resolution: make the old question clearly older than the subscriber
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE messages SET stored_at=stored_at-10 WHERE id=?1",
            [&old],
        )
        .unwrap();
    let s = add_sub(&t, json!({"name": "Late hook", "workspaces": [a.id]})).await;
    let new = question(&t, &a).await;
    for q in [&old, &new] {
        let m = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": "phones", "type": "text",
            "created_at": "2026-11-06T09:45:00Z", "ticket": "t_7k3f9q", "key": "DM1-12", "reply_to": q,
            "body": {"text": "Taken back: Ticket done", "taken_back": {"reason": "Ticket done"}}});
        let (st, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
        assert_eq!(st, 201, "{v}");
    }
    let (st, v) = events(&t, &s, "").await;
    assert_eq!(st, 200, "{v}");
    let closed: Vec<&Value> = v["items"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| e["type"] == "closed")
        .collect();
    assert_eq!(closed.len(), 1, "only the question it could see: {v}");
    assert_eq!(closed[0]["question_id"], new.as_str());
    assert!(
        !v.to_string().contains(old.as_str()),
        "the older question is never named: {v}"
    );
}

// ---------- format 2: reduced orch.msg/2 items and their state (message-standard.md §12.7, ORCH-2831) ----------

mod v2 {
    use super::*;
    use base64::engine::general_purpose::URL_SAFE_NO_PAD;
    use base64::Engine;
    use ed25519_dalek::{Signer, SigningKey};
    use futures_util::StreamExt;
    use orch_relay::msgsig;

    const AT: &str = "2026-12-02T09:00:00Z";
    const CONV: &str = "c_secondserver0001";

    fn msg(from: &str, to: &str, kind: &str, subtype: &str, extra: Value) -> Value {
        let mut m = json!({"schema": "orch.msg/2", "id": mid(), "from": from, "to": to, "chat": CONV,
            "created_at": AT, "kind": kind, "subtype": subtype,
            "ticket": {"id": "t_nm391q", "key": "ORCH-2535", "owner": from}});
        for (k, v) in extra.as_object().unwrap() {
            m[k] = v.clone();
        }
        m
    }

    fn note(w: &Ws, subtype: &str) -> Value {
        let mut m = msg(
            &w.id,
            "person",
            "message",
            subtype,
            json!({"summary": format!("A {subtype}"), "details": "- the long part with ORCH-2509"}),
        );
        if subtype == "update" {
            m["body"] = json!({"update": {"kind": "working"}});
        }
        m
    }

    fn request(w: &Ws) -> Value {
        msg(
            &w.id,
            "person",
            "request",
            "question",
            json!({"summary": "Plan ready. Start work?", "seq": 1,
            "request": {"options": [{"id": "start", "label": "Start work"}, {"id": "change", "label": "Change"}],
                "respondents": ["human:owner"], "question_id": "q1"}}),
        )
    }

    async fn post(t: &T, w: &Ws, m: &Value) {
        let (s, v) = t.call(w, "POST", "/v1/messages", Some(m.clone())).await;
        assert_eq!(s, 201, "{v}");
    }

    async fn sub2(t: &T, ws: &[&Ws], kinds: Value) -> Sub {
        let ids: Vec<&str> = ws.iter().map(|w| w.id.as_str()).collect();
        add_sub(
            t,
            json!({"name": "Bot", "workspaces": ids, "kinds": kinds, "format": 2}),
        )
        .await
    }

    fn id(m: &Value) -> String {
        m["id"].as_str().unwrap().to_string()
    }

    /// A browser with its own key (relay-api.md "Relay fan-out").
    async fn browser(t: &T, w: &Ws) -> (String, String, SigningKey) {
        let (s, v) = t
            .admin_json(
                "POST",
                "/admin/api/phones",
                Some(json!({"name": "My browser", "kind": "phone", "workspaces": [w.id]})),
            )
            .await;
        assert_eq!(s, 201, "{v}");
        let code = v["link"].as_str().unwrap().split("code=").nth(1).unwrap();
        let sk = SigningKey::from_bytes(&[7; 32]);
        let r = t
            .http
            .post(format!("{}/v1/phone/pair", t.base))
            .json(&json!({"code": code, "name": "dev",
                "public_key": URL_SAFE_NO_PAD.encode(sk.verifying_key().to_bytes())}))
            .send()
            .await
            .unwrap();
        assert_eq!(r.status(), 201);
        let v: Value = r.json().await.unwrap();
        t.as_old_browser(v["phone_id"].as_str().unwrap());
        (
            v["phone_id"].as_str().unwrap().into(),
            v["token"].as_str().unwrap().into(),
            sk,
        )
    }

    async fn browser_answers(t: &T, d: &(String, String, SigningKey), w: &Ws, q: &Value) {
        let m = json!({"schema": "orch.msg/2", "id": mid(), "from": d.0, "to": w.id, "chat": CONV,
            "created_at": AT, "kind": "message", "subtype": "answer", "reply_to": q["id"], "summary": "Start work",
            "answer": {"option": "start", "label": "Start work",
                "client_id": "11111111-1111-4111-8111-111111111111"}});
        let signed = serde_json::to_vec(&m).unwrap();
        let sig = d.2.sign(&msgsig::signature_input("msg", &signed));
        let mut body = m.clone();
        body["envelope"] = json!({"sig_v": 1, "key_id": msgsig::key_id(&d.2.verifying_key().to_bytes()),
            "signed": URL_SAFE_NO_PAD.encode(&signed), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())});
        let (s, v) = t
            .phone(
                &(d.0.clone(), d.1.clone()),
                "POST",
                "/v1/feed/messages",
                Some(body),
            )
            .await;
        assert_eq!(s, 201, "{v}");
    }

    #[tokio::test]
    async fn every_item_to_the_person_reduced_only_in_scope_and_by_switch() {
        let t = start().await;
        let (a, b, c) = (
            t.add_ws("Orch Dev").await,
            t.add_ws("Fernscout").await,
            t.add_ws("Other").await,
        );
        // default switches: Questions and Results on, Updates off
        let s = add_sub(
            &t,
            json!({"name": "Bot", "workspaces": [a.id], "format": 2}),
        )
        .await;
        let old = add_sub(&t, json!({"name": "Old", "workspaces": [a.id]})).await;
        let n = note(&a, "note");
        let q = request(&a);
        let u = note(&a, "update");
        let r = note(&a, "result");
        for m in [&n, &q, &u, &r] {
            post(&t, &a, m).await;
        }
        post(&t, &b, &note(&b, "note")).await; // not in scope
                                               // workspace to workspace: never an event
        t.rules(json!([rule(&a, &c, [true, false, false, false])]))
            .await;
        let (st, v) = t
            .call(
                &c,
                "PATCH",
                "/v1/me",
                Some(json!({"msg": {"versions": [1, 2], "actions": ["message"]}})),
            )
            .await;
        assert_eq!(st, 200, "{v}");
        let mut ww = note(&a, "note");
        ww["to"] = c.id.clone().into();
        post(&t, &a, &ww).await;
        // an old v1 text to the phones is not a format 2 event
        update(&t, &a, "result", "v1 done").await;
        let (st, v) = events(&t, &s, "").await;
        assert_eq!(st, 200, "{v}");
        assert_eq!(
            ids(&v),
            vec![id(&n), id(&q), id(&r)],
            "no update with Updates off"
        );
        let items = v["items"].as_array().unwrap();
        let e = &items[0];
        assert_eq!(e["workspace"], json!({"id": a.id, "name": "Orch Dev"}));
        assert_eq!(e["message"]["summary"], "A note");
        assert_eq!(e["message"]["via"]["by"], "workspace");
        assert_eq!(e["message"]["ticket"]["key"], "ORCH-2535");
        assert!(e["message"].get("details").is_none(), "never details: {e}");
        assert!(
            e.get("type").is_none() && e.get("v").is_none(),
            "no v1 fields: {e}"
        );
        let qe = &items[1]["message"];
        assert_eq!(qe["kind"], "request");
        assert!(qe.get("request").is_none(), "never the options: {qe}");
        // the old format still sees only the v1 event
        let (_, v) = events(&t, &old, "").await;
        assert_eq!(v["items"].as_array().unwrap().len(), 1);
        assert_eq!(v["items"][0]["type"], "update");
        // Updates on (edit applies at once), Results off
        let (st, _) = t
            .admin_json(
                "PATCH",
                &format!("/admin/api/subscribers/{}", s.id),
                Some(json!({"kinds": {"updates": true, "results": false}})),
            )
            .await;
        assert_eq!(st, 200);
        assert_eq!(
            ids(&events(&t, &s, "").await.1),
            vec![id(&n), id(&q), id(&u)]
        );
    }

    #[tokio::test]
    async fn state_events_value_line_relay_field_read_and_ticket_light_never_a_grant() {
        let t = start().await;
        let a = t.add_ws("Orch Dev").await;
        let s = sub2(&t, &[&a], json!({"updates": true})).await;
        let q = request(&a);
        post(&t, &a, &q).await;
        let d = browser(&t, &a).await;
        browser_answers(&t, &d, &a, &q).await;
        // the dashboard's read mark and the ticket's light
        let rd = msg(
            &a.id,
            "person",
            "state",
            "read",
            json!({"state": {"reader": "human:workspace", "read_up_to": 1, "at": AT}}),
        );
        let mut rd = rd;
        rd.as_object_mut().unwrap().remove("ticket");
        post(&t, &a, &rd).await;
        let tk = msg(
            &a.id,
            "person",
            "state",
            "ticket",
            json!({"state": {"ticket_view": {"title": "Test the second server", "status": "active",
                "summary": "secret plan", "done": 1, "total": 3, "checklist": [{"text": "secret step", "done": true}],
                "history_tail": [], "attachments": [], "running": true}, "rev": 4, "at": AT}}),
        );
        post(&t, &a, &tk).await;
        // an Always is never told to another system
        let mut gr = msg(
            &a.id,
            "person",
            "state",
            "grant",
            json!({"state": {"grant": {"id": "g_0000000000000001", "sender": a.id, "receiver": a.id,
                "action": "start_ticket", "scope": {"of": "chat", "chat": CONV}, "created_by": "human:Severin",
                "created_at": AT}, "at": AT}}),
        );
        gr.as_object_mut().unwrap().remove("ticket");
        post(&t, &a, &gr).await;
        let (st, v) = events(&t, &s, "").await;
        assert_eq!(st, 200, "{v}");
        let items = v["items"].as_array().unwrap();
        let kinds: Vec<String> = items
            .iter()
            .map(|e| {
                format!(
                    "{}:{}",
                    e["message"]["kind"].as_str().unwrap(),
                    e["message"]["subtype"].as_str().unwrap()
                )
            })
            .collect();
        // the browser's own answer goes to the workspace, not to the person: only its settled state shows
        assert_eq!(
            kinds,
            [
                "request:question",
                "state:item",
                "state:read",
                "state:ticket"
            ]
        );
        let se = &items[1]["message"];
        assert_eq!(se["from"], a.id, "the owner's item");
        assert_eq!(se["state"]["value"], "answered");
        assert_eq!(se["state"]["where"], "browser");
        assert_eq!(se["state"]["of"], q["id"]);
        assert_eq!(se["relay"]["settled"], true);
        assert!(se["state"].get("by").is_none(), "never who: {se}");
        let re = &items[2]["message"]["state"];
        assert_eq!(re["read_up_to"], 1);
        let te = &items[3]["message"]["state"];
        assert_eq!(
            te["ticket_view"],
            json!({"title": "Test the second server", "status": "active"})
        );
        // Questions off: the request and its state go; the read mark stays
        t.admin_json(
            "PATCH",
            &format!("/admin/api/subscribers/{}", s.id),
            Some(json!({"kinds": {"questions": false, "updates": false}})),
        )
        .await;
        let (_, v) = events(&t, &s, "").await;
        let left: Vec<String> = v["items"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["message"]["subtype"].as_str().unwrap().to_string())
            .collect();
        assert_eq!(left, ["read"]);
    }

    #[tokio::test]
    async fn a_group_chat_item_reaches_the_subscribers_of_every_member() {
        let t = start().await;
        let a = t.add_ws("Orch Dev").await;
        let b = t.add_ws("Management").await;
        t.rules(json!([
            rule(&a, &b, [true, false, false, false]),
            rule(&b, &a, [true, false, false, false])
        ]))
        .await;
        let chat = orch_relay::fanout::ms_chat_id(&a.id, "t_nm391q");
        let (st, v) = t
            .call(
                &a,
                "PUT",
                &format!("/v1/chats/{chat}"),
                Some(json!({"ticket": "t_nm391q", "members": [a.id, b.id]})),
            )
            .await;
        assert_eq!(st, 200, "{v}");
        let sb = sub2(&t, &[&b], json!({})).await;
        let mut m = note(&a, "note");
        m["to"] = chat.clone().into();
        m["chat"] = chat.clone().into();
        m["seq"] = 1.into();
        post(&t, &a, &m).await;
        let (_, v) = events(&t, &sb, "").await;
        assert_eq!(ids(&v), vec![id(&m)]);
        assert_eq!(
            v["items"][0]["workspace"]["name"], "Orch Dev",
            "the sender's name"
        );
        assert_eq!(v["items"][0]["message"]["to"], chat);
    }

    #[tokio::test]
    async fn stream_names_events_msg_and_resumes_with_last_event_id() {
        let t = start().await;
        let a = t.add_ws("Orch Dev").await;
        let s = sub2(&t, &[&a], json!({})).await;
        let first = note(&a, "note");
        post(&t, &a, &first).await;
        let second = note(&a, "result");
        post(&t, &a, &second).await;
        let r = t
            .http
            .get(format!("{}/v1/sub/{}/stream", t.base, s.token))
            .header("last-event-id", id(&first))
            .send()
            .await
            .unwrap();
        assert_eq!(r.status(), 200);
        let mut body = r.bytes_stream();
        let mut buf = String::new();
        let block = loop {
            if let Some(end) = buf.find("\n\n") {
                let b: String = buf.drain(..end + 2).collect();
                if b.contains("data:") {
                    break b;
                }
                continue;
            }
            let chunk = tokio::time::timeout(std::time::Duration::from_secs(5), body.next())
                .await
                .expect("an event within 5 s")
                .unwrap()
                .unwrap();
            buf.push_str(&String::from_utf8_lossy(&chunk));
        };
        assert!(block.contains("event: msg"), "{block}");
        assert!(
            block.contains(&format!("id: {}", id(&second))),
            "resumed after the first: {block}"
        );
    }

    type Sent = (Vec<(String, String)>, Vec<u8>);

    #[derive(Default)]
    struct Catch(Mutex<Vec<Sent>>);

    #[async_trait::async_trait]
    impl Deliver for Catch {
        async fn post(&self, _url: &str, h: Vec<(&'static str, String)>, body: Vec<u8>) -> Outcome {
            let h = h.into_iter().map(|(k, v)| (k.to_string(), v)).collect();
            self.0.lock().unwrap().push((h, body));
            Outcome {
                status: Some(200),
                detail: String::new(),
            }
        }
    }

    #[tokio::test]
    async fn push_sends_the_same_event_signed_with_hmac() {
        let t = start().await;
        let a = t.add_ws("Orch Dev").await;
        let got = Arc::new(Catch::default());
        t.app.subs.set_deliver(got.clone());
        let s = add_sub(
            &t,
            json!({"name": "Hook", "workspaces": [a.id], "format": 2,
                "push_url": "https://hooks.example.com/orch"}),
        )
        .await;
        let n = note(&a, "note");
        post(&t, &a, &n).await;
        orch_relay::subs_push::round(&t.app, &s.id).await;
        let sent = got.0.lock().unwrap().clone();
        assert_eq!(sent.len(), 1);
        let (h, body) = &sent[0];
        let e: Value = serde_json::from_slice(body).unwrap();
        assert_eq!(e["id"], n["id"]);
        assert_eq!(e["message"]["summary"], "A note");
        assert!(e["message"].get("details").is_none());
        let ts: i64 = header(h, "x-orch-timestamp").parse().unwrap();
        assert_eq!(
            header(h, "x-orch-signature"),
            subs_push::sign(s.secret.as_deref().unwrap(), ts, body)
        );
        assert_eq!(header(h, "x-orch-event-id"), id(&n));
    }

    #[tokio::test]
    async fn format_is_checked_shown_and_switchable_and_files_stay_closed() {
        let t = start().await;
        let a = t.add_ws("Orch Dev").await;
        for bad in [json!(3), json!("2"), json!(true)] {
            let (st, v) = t
                .admin_json(
                    "POST",
                    "/admin/api/subscribers",
                    Some(json!({"name": "Bot", "workspaces": [a.id], "format": bad})),
                )
                .await;
            assert_eq!(st, 422, "{v}");
        }
        let s = add_sub(&t, json!({"name": "Bot", "workspaces": [a.id]})).await;
        let (_, list) = t.admin_json("GET", "/admin/api/subscribers", None).await;
        assert_eq!(
            list["items"][0]["format"], 1,
            "old format until the cut-over"
        );
        let n = note(&a, "note");
        post(&t, &a, &n).await;
        assert!(ids(&events(&t, &s, "").await.1).is_empty());
        let (st, v) = t
            .admin_json(
                "PATCH",
                &format!("/admin/api/subscribers/{}", s.id),
                Some(json!({"format": 2, "kinds": {"files": true}, "can_download": true})),
            )
            .await;
        assert_eq!(st, 200, "{v}");
        assert_eq!(v["subscriber"]["format"], 2);
        assert_eq!(ids(&events(&t, &s, "").await.1), vec![id(&n)]);
        let (st, _) = get(&t, &format!("/v1/sub/{}/files/b_0000000000000001", s.token)).await;
        assert_eq!(st, 404, "format 2 events carry no files");
    }
}

#[tokio::test]
async fn v2_state_of_an_item_from_before_the_subscriber_is_not_an_event() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let q = json!({"schema": "orch.msg/2", "id": mid(), "from": a.id, "to": "person", "chat": "c_secondserver0001",
        "created_at": "2026-12-02T09:00:00Z", "kind": "request", "subtype": "question", "seq": 1,
        "ticket": {"id": "t_nm391q", "key": "ORCH-2535", "owner": a.id},
        "summary": "Plan ready. Start work?", "request": {"options": [{"id": "start", "label": "Start work"}, {"id": "change", "label": "Change"}],
            "respondents": ["human:owner"], "question_id": "q1"}});
    assert_eq!(
        t.call(&a, "POST", "/v1/messages", Some(q.clone())).await.0,
        201
    );
    // the subscriber is made later (its creation time is in whole seconds: move the question back)
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE messages SET stored_at=stored_at-10 WHERE id=?1",
            [q["id"].as_str().unwrap()],
        )
        .unwrap();
    let s = add_sub(
        &t,
        json!({"name": "Bot", "workspaces": [a.id], "format": 2}),
    )
    .await;
    let st = json!({"schema": "orch.msg/2", "id": mid(), "from": a.id, "to": "person", "chat": "c_secondserver0001",
        "created_at": "2026-12-02T09:00:00Z", "kind": "state", "subtype": "item", "reply_to": q["id"],
        "state": {"of": q["id"], "value": "expired", "where": "workspace", "by": "human:workspace", "rev": 1,
            "at": "2026-12-02T09:00:00Z"}});
    let (code, v) = t.call(&a, "POST", "/v1/messages", Some(st)).await;
    assert_eq!(code, 201, "{v}");
    let (_, v) = events(&t, &s, "").await;
    assert!(ids(&v).is_empty(), "{v}");
}
