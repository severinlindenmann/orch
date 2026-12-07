//! Discard on the phone (contracts/relay-api.md "Discard on the phone", ORCH-3336): replays every `relay` entry of
//! contracts/vectors/phone-discard-v1.json against the relay itself, each in a fresh relay.
mod common;
use common::*;
use orch_relay::store;
use serde_json::{json, Value};

fn vectors() -> Value {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../contracts/vectors/phone-discard-v1.json");
    serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}

#[tokio::test]
async fn replay_relay_vectors() {
    let data = vectors();
    for entry in data["relay"].as_array().unwrap() {
        let name = entry["name"].as_str().unwrap();
        let t = start().await;
        let ws = t.add_ws("Sender").await;
        let phone = t.pair_phone(&[&ws]).await;
        for q in data["questions"].as_array().unwrap() {
            let mut body = json!({"question_id": q["question_id"], "title": "Ticket", "text": "Shall I go on?",
                "options": ["yes", "no"], "recommended": null});
            match q["kind"].as_str().unwrap() {
                "review" => {
                    body["review"] = json!(true);
                    body["options"] = json!(["accept", "changes"]);
                    body["text"] = json!("Is this done?");
                }
                "proposal" => {
                    body["proposal"] = json!("make_ticket");
                    body["options"] = json!(["make", "not_now"]);
                }
                _ => {}
            }
            let mut msg = json!({"schema": "orch.msg/1", "id": q["id"], "from": ws.id, "to": "phones",
                "type": "question", "created_at": "2026-11-15T09:00:00Z", "body": body});
            if let Some(tk) = q["ticket"].as_str() {
                msg["ticket"] = json!(tk);
            }
            let (s, v) = t.call(&ws, "POST", "/v1/messages", Some(msg)).await;
            assert_eq!(s, 201, "{name}: fixture question {}: {v}", q["id"]);
        }
        let (status, resp) = t
            .phone(
                &phone,
                "POST",
                "/v1/phone/answer",
                Some(entry["request"].clone()),
            )
            .await;
        assert_eq!(
            status,
            entry["status"].as_u64().unwrap() as u16,
            "{name}: {resp}"
        );
        if let Some(code) = entry["error"].as_str() {
            assert_eq!(resp["error"], code, "{name}: {resp}");
        }
        let c = t.app.db.lock().unwrap();
        if status == 201 {
            let stored = store::get_msg(&c, resp["id"].as_str().unwrap())
                .unwrap()
                .unwrap();
            let (mut b, _) = store::open_payload(&t.app.key, &stored);
            let o = b.as_object_mut().unwrap();
            assert!(o.remove("answered_by").is_some(), "{name}");
            o.remove("client_id");
            assert_eq!(b, entry["body"], "{name}: the answer body handed on");
        } else {
            let n: i64 = c
                .query_row(
                    "SELECT COUNT(*) FROM messages WHERE type='answer'",
                    [],
                    |r| r.get(0),
                )
                .unwrap();
            assert_eq!(n, 0, "{name}: a refused discard stores nothing");
        }
    }
}

/// A discard is a normal answer for the first-answer-wins rule: a later answer is refused.
#[tokio::test]
async fn discard_closes_the_question_for_every_phone() {
    let t = start().await;
    let ws = t.add_ws("Sender").await;
    let phone = t.pair_phone(&[&ws]).await;
    let other = t.pair_phone(&[&ws]).await;
    let q = json!({"schema": "orch.msg/1", "id": "m_dq00000000000001", "from": ws.id, "to": "phones", "type": "question",
        "created_at": "2026-11-15T09:00:00Z", "ticket": "t_7k3f9q",
        "body": {"question_id": "q1", "title": "Ticket", "text": "Shall I go on?", "options": ["yes", "no"], "recommended": null}});
    assert_eq!(t.call(&ws, "POST", "/v1/messages", Some(q)).await.0, 201);
    let (s, v) = t
        .phone(&phone, "POST", "/v1/phone/answer",
            Some(json!({"question_message_id": "m_dq00000000000001", "answer": "Discarded", "discard": true})))
        .await;
    assert_eq!(s, 201, "{v}");
    let (s, v) = t
        .phone(
            &other,
            "POST",
            "/v1/phone/answer",
            Some(json!({"question_message_id": "m_dq00000000000001", "answer": "yes"})),
        )
        .await;
    assert_eq!(s, 409, "{v}");
    assert_eq!(v["error"], "already_answered");
    let inbox = t.inbox(&ws).await;
    let a = inbox
        .iter()
        .find(|m| m["type"] == "answer")
        .expect("the discard reaches the workspace");
    assert_eq!(a["body"]["discard"], true, "{a}");
    assert_eq!(a["reply_to"], "m_dq00000000000001");
}
