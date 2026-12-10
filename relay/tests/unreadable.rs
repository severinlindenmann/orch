//! ORCH-3731 (owner's pick): a stored message the relay cannot open (wrong master key, damaged row) is held back
//! from every receiver and logged; it is never handed out empty to be acked, and it goes out once it opens again.
mod common;
use common::*;
use serde_json::{json, Value};

async fn pair(t: &T) -> (Ws, Ws) {
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    t.rules(json!([rule(&a, &b, [true, true, true, true])]))
        .await;
    (a, b)
}

async fn sent(t: &T, from: &Ws, to: &str, text: &str) -> String {
    let (s, v) = t.send(from, to, "text", json!({"text": text})).await;
    assert_eq!(s, 201, "{v}");
    v["id"].as_str().unwrap().to_string()
}

/// Damages the stored payload of `id`; returns the bytes it had, to put back.
fn damage(t: &T, id: &str) -> Vec<u8> {
    let c = t.app.db.lock().unwrap();
    let old: Vec<u8> = c
        .query_row("SELECT payload FROM messages WHERE id=?1", [id], |r| {
            r.get(0)
        })
        .unwrap();
    c.execute("UPDATE messages SET payload=x'00ff00ff' WHERE id=?1", [id])
        .unwrap();
    old
}

fn restore(t: &T, id: &str, payload: Vec<u8>) {
    let c = t.app.db.lock().unwrap();
    c.execute(
        "UPDATE messages SET payload=?1 WHERE id=?2",
        rusqlite::params![payload, id],
    )
    .unwrap();
}

fn acked(t: &T, id: &str) -> bool {
    let c = t.app.db.lock().unwrap();
    c.query_row(
        "SELECT acked_at IS NOT NULL FROM messages WHERE id=?1",
        [id],
        |r| r.get(0),
    )
    .unwrap()
}

fn texts(items: &[Value], at: &str) -> Vec<String> {
    items
        .iter()
        .map(|x| {
            x.pointer(at)
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string()
        })
        .collect()
}

#[tokio::test]
async fn inbox_holds_back_unreadable_and_delivers_it_once_it_opens() {
    let t = start().await;
    let (a, b) = pair(&t).await;
    let m1 = sent(&t, &a, &b.id, "one").await;
    let bad = sent(&t, &a, &b.id, "two").await;
    let m3 = sent(&t, &a, &b.id, "three").await;
    let old = damage(&t, &bad);

    let items = t.inbox(&b).await;
    assert_eq!(
        texts(&items, "/body/text"),
        ["one", "three"],
        "held back, not served empty"
    );
    let (s, _) = t
        .call(&b, "POST", "/v1/inbox/ack", Some(json!({"ids": [m1, m3]})))
        .await;
    assert_eq!(s, 204);
    assert!(t.inbox(&b).await.is_empty());
    assert!(!acked(&t, &bad), "never acked by mistake");

    // the admin fixes it: it goes out as usual
    restore(&t, &bad, old);
    let items = t.inbox(&b).await;
    assert_eq!(texts(&items, "/body/text"), ["two"]);
}

#[tokio::test]
async fn inbox_page_of_only_unreadable_still_leads_on() {
    let t = start().await;
    let (a, b) = pair(&t).await;
    let bad = sent(&t, &a, &b.id, "bad").await;
    sent(&t, &a, &b.id, "good").await;
    damage(&t, &bad);
    let (s, v) = t.call(&b, "GET", "/v1/inbox?limit=1", None).await;
    assert_eq!(s, 200, "{v}");
    assert!(v["items"].as_array().unwrap().is_empty(), "{v}");
    let next = v["next"].as_str().expect("a full page leads on");
    let (_, v) = t
        .call(&b, "GET", &format!("/v1/inbox?limit=1&after={next}"), None)
        .await;
    assert_eq!(
        texts(v["items"].as_array().unwrap(), "/body/text"),
        ["good"]
    );
}

#[tokio::test]
async fn phone_lists_hold_back_unreadable() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    sent(&t, &a, "phones", "fine").await;
    let bad = sent(&t, &a, "phones", "broken").await;
    damage(&t, &bad);
    let (s, v) = t.phone(&p, "GET", "/v1/phone/messages", None).await;
    assert_eq!(s, 200, "{v}");
    let got = texts(v["items"].as_array().unwrap(), "/message/body/text");
    assert!(got.contains(&"fine".to_string()), "{v}");
    assert!(!got.iter().any(|x| x.is_empty() || x == "broken"), "{v}");

    let q = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": "phones", "type": "question",
        "ticket": "t_7k3f9q", "created_at": "2026-11-04T10:00:00Z",
        "body": {"question_id": "q1", "text": "Which?", "options": ["X", "Y"], "recommended": null}});
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(q)).await;
    assert_eq!(s, 201, "{v}");
    let qid = v["id"].as_str().unwrap().to_string();
    let (_, v) = t.phone(&p, "GET", "/v1/phone/questions", None).await;
    assert_eq!(v["items"].as_array().unwrap().len(), 1, "{v}");
    damage(&t, &qid);
    let (s, v) = t.phone(&p, "GET", "/v1/phone/questions", None).await;
    assert_eq!(s, 200, "{v}");
    assert!(v["items"].as_array().unwrap().is_empty(), "held back: {v}");
}
