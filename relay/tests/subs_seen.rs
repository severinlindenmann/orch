//! Subscribers seen by a workspace (relay-api.md, ORCH-4577): `GET /v1/subscribers` lists only the subscribers
//! whose current scope holds the caller, with this workspace's deliveries only, and never a secret, the push
//! address, the subscriber's other workspaces or a receiver's raw answer.
mod common;
use common::*;
use orch_relay::subs_push::{self, Deliver, Outcome};
use serde_json::{json, Value};
use std::sync::{Arc, Mutex};

async fn add_sub(t: &T, body: Value) -> (String, String) {
    let (s, v) = t
        .admin_json("POST", "/admin/api/subscribers", Some(body))
        .await;
    assert_eq!(s, 201, "{v}");
    (
        v["subscriber"]["id"].as_str().unwrap().into(),
        v["token"].as_str().unwrap().into(),
    )
}

async fn update(t: &T, w: &Ws, key: &str, text: &str) -> String {
    let id = mid();
    let m = json!({"schema": "orch.msg/1", "id": id, "from": w.id, "to": "phones", "type": "text",
        "created_at": "2026-11-06T09:41:00Z", "ticket": "t_7k3f9q", "key": key,
        "body": {"text": text, "update": {"kind": "result", "title": "March export"}}});
    let (s, v) = t.call(w, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    id
}

async fn pull(t: &T, token: &str) {
    let r = t
        .http
        .get(format!("{}/v1/sub/{token}/events", t.base))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status().as_u16(), 200);
}

async fn seen(t: &T, w: &Ws) -> Value {
    let (s, v) = t.call(w, "GET", "/v1/subscribers", None).await;
    assert_eq!(s, 200, "{v}");
    v
}

fn names(v: &Value) -> Vec<String> {
    v["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["name"].as_str().unwrap().to_string())
        .collect()
}

#[tokio::test]
async fn only_subscribers_in_scope_now_and_only_own_deliveries() {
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
    let gid = g["id"].as_str().unwrap().to_string();
    t.admin_json(
        "PATCH",
        &format!("/admin/api/workspaces/{}", b.id),
        Some(json!({"group": gid})),
    )
    .await;
    let (_, tok) = add_sub(
        &t,
        json!({"name": "Team chat bot", "workspaces": [a.id], "groups": [gid],
            "kinds": {"updates": true, "questions": true, "results": true, "files": false},
            "can_answer": true}),
    )
    .await;
    update(&t, &a, "AA-1", "a done").await;
    update(&t, &b, "BB-7", "b done").await;
    pull(&t, &tok).await;
    pull(&t, &tok).await; // a re-read is the same delivery, never a new row

    let va = seen(&t, &a).await;
    assert_eq!(names(&va), vec!["Team chat bot"]);
    let it = &va["items"][0];
    assert_eq!(it["mode"], "pull");
    assert_eq!(it["state"], "reading");
    assert_eq!(it["kinds"]["results"], true);
    let d = it["deliveries"].as_array().unwrap();
    assert_eq!(d.len(), 1, "only A's own event: {it}");
    assert_eq!(d[0]["what"], "AA-1 result");
    assert_eq!(
        (d[0]["ok"].as_bool(), d[0]["status"].as_str()),
        (Some(true), Some("ok"))
    );
    // nothing that belongs to the admin or to another workspace
    for k in [
        "token",
        "token_hash",
        "push",
        "push_url",
        "push_secret",
        "workspaces",
        "groups",
        "can_answer",
        "can_download",
        "last_seen",
        "streams",
    ] {
        assert!(it.get(k).is_none(), "{k} must not be shown: {it}");
    }
    let raw = va.to_string();
    assert!(
        !raw.contains(&b.id) && !raw.contains("BB-7") && !raw.contains(&gid),
        "{raw}"
    );

    let vb = seen(&t, &b).await;
    assert_eq!(vb["items"][0]["deliveries"][0]["what"], "BB-7 result");
    assert_eq!(vb["items"][0]["deliveries"].as_array().unwrap().len(), 1);
    assert_eq!(seen(&t, &c).await["items"], json!([]), "C is in no scope");

    // B leaves the group: the subscriber disappears for B at once
    t.admin_json("DELETE", &format!("/admin/api/groups/{gid}"), None)
        .await;
    assert_eq!(seen(&t, &b).await["items"], json!([]));
}

#[tokio::test]
async fn needs_workspace_auth() {
    let t = start().await;
    let r = t
        .http
        .get(format!("{}/v1/subscribers", t.base))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status().as_u16(), 401);
    let a = t.add_ws("A").await;
    let bad = Ws {
        id: a.id.clone(),
        token: "wrong".into(),
    };
    let (s, _) = t.call(&bad, "GET", "/v1/subscribers", None).await;
    assert_eq!(s, 401);
}

#[derive(Default)]
struct Receiver {
    outcome: Mutex<Option<Outcome>>,
}

#[async_trait::async_trait]
impl Deliver for Receiver {
    async fn post(&self, _: &str, _: Vec<(&'static str, String)>, _: Vec<u8>) -> Outcome {
        let o = self.outcome.lock().unwrap();
        let o = o.as_ref().unwrap();
        Outcome {
            status: o.status,
            detail: o.detail.clone(),
        }
    }
}

#[tokio::test]
async fn push_state_is_this_workspaces_and_raw_answers_never_leak() {
    let t = start().await;
    let recv = Arc::new(Receiver::default());
    t.app.subs.set_deliver(recv.clone());
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let (sid, _) = add_sub(
        &t,
        json!({"name": "Reporting script", "workspaces": [a.id, b.id],
            "push_url": "https://hooks.example.com/orch?key=PUSHSECRET42"}),
    )
    .await;
    // A's event is delivered
    *recv.outcome.lock().unwrap() = Some(Outcome {
        status: Some(200),
        detail: String::new(),
    });
    update(&t, &a, "AA-1", "one").await;
    subs_push::tick(&t.app).await;
    // B's event fails with words that echo the address
    *recv.outcome.lock().unwrap() = Some(Outcome {
        status: None,
        detail: "error sending request for url (https://hooks.example.com/orch?key=PUSHSECRET42)"
            .into(),
    });
    update(&t, &b, "BB-2", "two").await;
    subs_push::tick(&t.app).await;

    let va = seen(&t, &a).await;
    let it = &va["items"][0];
    assert_eq!(
        (it["mode"].as_str(), it["state"].as_str()),
        (Some("push"), Some("ok")),
        "{it}"
    );
    assert_eq!(it["fails_in_a_row"], 0, "B's failure says nothing about A");
    assert!(it["last_ok_at"].is_string());

    let vb = seen(&t, &b).await;
    let it = &vb["items"][0];
    assert_eq!(it["state"], "failing");
    assert_eq!(it["fails_in_a_row"], 1);
    assert_eq!(it["last_ok_at"], Value::Null);
    assert_eq!(it["deliveries"][0]["status"], "no_answer");
    for v in [&va, &vb] {
        let raw = v.to_string();
        assert!(
            !raw.contains("PUSHSECRET42") && !raw.contains("hooks.example.com"),
            "{raw}"
        );
    }

    // a removed subscriber leaves nothing behind
    t.admin_json("DELETE", &format!("/admin/api/subscribers/{sid}"), None)
        .await;
    assert_eq!(seen(&t, &a).await["items"], json!([]));
    let n: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM sub_deliveries", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, 0);
}

fn no_wait(t: &T) {
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE subscribers SET push_next_at=0", [])
        .unwrap();
}

fn answers(recv: &Receiver, status: u16) {
    *recv.outcome.lock().unwrap() = Some(Outcome {
        status: Some(status),
        detail: String::new(),
    });
}

#[tokio::test]
async fn failed_tries_are_counted_and_a_stopped_push_says_so_only_to_its_own_workspace() {
    let t = start().await;
    let recv = Arc::new(Receiver::default());
    t.app.subs.set_deliver(recv.clone());
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let (sid, _) = add_sub(
        &t,
        json!({"name": "Reporting script", "workspaces": [a.id, b.id],
            "push_url": "https://hooks.example.com/orch"}),
    )
    .await;
    let item = |v: Value| {
        let it = &v["items"][0];
        (
            it["state"].as_str().unwrap().to_string(),
            it["fails_in_a_row"].as_i64().unwrap(),
            it["stopped"].as_bool().unwrap_or(false),
        )
    };
    let is = |s: &str, n: i64, stopped: bool| (s.to_string(), n, stopped);

    // three failed tries of one event, then it goes through
    answers(&recv, 502);
    update(&t, &a, "AA-1", "one").await;
    for n in 1..=3 {
        subs_push::tick(&t.app).await;
        assert_eq!(item(seen(&t, &a).await), is("failing", n, false));
        no_wait(&t);
    }
    answers(&recv, 200);
    subs_push::tick(&t.app).await;
    assert_eq!(item(seen(&t, &a).await), is("ok", 0, false));

    // B's event fails until the relay gives up; B is told, A is not (also with an event of its own waiting)
    answers(&recv, 502);
    update(&t, &b, "BB-2", "two").await;
    update(&t, &a, "AA-3", "three").await;
    for _ in 0..=subs_push::BACKOFF.len() {
        assert!(!item(seen(&t, &b).await).2, "still trying");
        no_wait(&t);
        subs_push::tick(&t.app).await;
    }
    assert_eq!(item(seen(&t, &b).await), is("failing", 6, true));
    assert_eq!(item(seen(&t, &a).await), is("ok", 0, false));

    // nothing tries it again, so three days later it still says so
    {
        let c = t.app.db.lock().unwrap();
        let old = 4 * 24 * 3600;
        c.execute("UPDATE sub_deliveries SET at=at-?1", [old])
            .unwrap();
        orch_relay::subs_seen::purge(&c, orch_relay::util::now()).unwrap();
    }
    assert_eq!(item(seen(&t, &b).await), is("failing", 6, true));

    // the admin starts it again: no longer stopped, and 0 once it is delivered
    let (s, _) = t
        .admin_json(
            "POST",
            &format!("/admin/api/subscribers/{sid}/push/retry"),
            None,
        )
        .await;
    assert_eq!(s, 200);
    assert!(!item(seen(&t, &b).await).2);
    answers(&recv, 200);
    subs_push::tick(&t.app).await;
    assert_eq!(item(seen(&t, &b).await), is("ok", 0, false));
}

#[tokio::test]
async fn an_older_database_gets_the_count_and_the_stop_of_a_failing_receiver() {
    let t = start().await;
    let recv = Arc::new(Receiver::default());
    t.app.subs.set_deliver(recv.clone());
    let a = t.add_ws("A").await;
    add_sub(
        &t,
        json!({"name": "Hook", "workspaces": [a.id], "push_url": "https://hooks.example.com/orch"}),
    )
    .await;
    answers(&recv, 200);
    update(&t, &a, "AA-1", "one").await;
    subs_push::tick(&t.app).await;
    answers(&recv, 502);
    update(&t, &a, "AA-2", "two").await;
    for _ in 0..=subs_push::BACKOFF.len() {
        no_wait(&t);
        subs_push::tick(&t.app).await;
    }
    {
        let c = t.app.db.lock().unwrap();
        c.execute_batch(
            "ALTER TABLE sub_deliveries DROP COLUMN fails;
             ALTER TABLE sub_deliveries DROP COLUMN stopped;",
        )
        .unwrap();
        orch_relay::subs_seen::init(&c).unwrap();
        orch_relay::subs_seen::init(&c).unwrap(); // a second start changes nothing
    }
    let v = seen(&t, &a).await;
    let it = &v["items"][0];
    assert_eq!(it["fails_in_a_row"], 6, "{it}");
    assert_eq!(it["stopped"], true);
}

#[test]
fn status_classes() {
    use orch_relay::subs_seen::class;
    assert_eq!(class(Some(204), ""), "ok");
    assert_eq!(class(Some(404), ""), "http_4xx");
    assert_eq!(class(Some(502), ""), "http_5xx");
    assert_eq!(class(Some(302), ""), "http_other");
    assert_eq!(class(None, "refused: private address"), "refused");
    assert_eq!(class(None, "operation timed out"), "timeout");
    assert_eq!(class(None, "connection reset"), "no_answer");
}

#[tokio::test]
async fn answer_has_exactly_the_fields_of_the_contract_vector() {
    let vec: Value = serde_json::from_str(include_str!(
        "../../contracts/vectors/workspace-subscribers-v1.json"
    ))
    .unwrap();
    let keys = |v: &Value| {
        let mut k: Vec<String> = v.as_object().unwrap().keys().cloned().collect();
        k.sort();
        k
    };
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, tok) = add_sub(&t, json!({"name": "Bot", "workspaces": [a.id]})).await;
    update(&t, &a, "AA-1", "one").await;
    pull(&t, &tok).await;
    let v = seen(&t, &a).await;
    assert_eq!(keys(&v), vec!["items".to_string(), "next".to_string()]);
    assert_eq!(keys(&v["items"][0]), keys(&vec["items"][0]));
    assert_eq!(
        keys(&v["items"][0]["deliveries"][0]),
        keys(&vec["items"][0]["deliveries"][0])
    );
    assert_eq!(
        keys(&v["items"][0]["kinds"]),
        keys(&vec["items"][0]["kinds"])
    );
}
