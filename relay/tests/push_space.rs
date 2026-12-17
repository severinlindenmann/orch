//! ORCH-4413 (Space Review 2, relay-api.md "Questions"): the push of a question whose ticket is in a Space starts
//! with the Space's name ("World Trip 2027 · ORCH-1 · <question>"). A Space against message.schema.json is refused
//! like any other wrong field; a name the schema lets through but that is not fit for a push (a bidi or zero-width
//! character, only blanks) is left out of the push. A text never gets it.
mod common;
use common::*;
use serde_json::{json, Value};

/// The pushes one message to a fresh relay's paired phone gives.
async fn pushes_of(kind: &str, body: Value) -> Vec<Value> {
    let (s, p) = send(kind, body).await;
    assert_eq!(s, 201);
    p
}

/// The answer to the send and the pushes it gave.
async fn send(kind: &str, body: Value) -> (u16, Vec<Value>) {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    t.phone(
        &p,
        "POST",
        "/v1/phone/push",
        Some(json!({"apns_token": "abcdef0123000000000000000000000000000000000000000000000000000000", "sandbox": true})),
    )
    .await;
    let m = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": "phones", "type": kind,
        "created_at": "2026-12-17T08:00:00Z", "ticket": "t_aaaaaa", "key": "ORCH-1", "body": body});
    let (s, _) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
    let sent = t.push.sent.lock().unwrap();
    (s, sent.iter().map(|x| x.2.clone()).collect())
}

fn question(space: Value) -> Value {
    json!({"question_id": "q1", "title": "Book flights", "text": "Which day?", "options": ["Monday", "Friday"],
        "recommended": "Monday", "space": space})
}

#[tokio::test]
async fn a_space_question_push_starts_with_the_space_name() {
    let p = pushes_of(
        "question",
        question(json!({"id": "s_trip27", "name": "World Trip 2027"})),
    )
    .await;
    assert_eq!(p.len(), 1);
    assert_eq!(
        p[0]["aps"]["alert"]["body"],
        "World Trip 2027 · ORCH-1 · Which day?"
    );
}

#[tokio::test]
async fn a_long_space_name_is_cut_so_the_question_still_shows() {
    let name = format!("{} end", "Long name ".repeat(7)); // 74 characters, fit for the contract
    let p = pushes_of(
        "question",
        question(json!({"id": "s_trip27", "name": name})),
    )
    .await;
    let body = p[0]["aps"]["alert"]["body"].as_str().unwrap().to_string();
    assert!(body.ends_with("… · ORCH-1 · Which day?"), "{body}");
    assert_eq!(
        body.split(" · ").next().unwrap().chars().count(),
        39,
        "{body}"
    );
}

#[tokio::test]
async fn a_question_in_no_space_is_pushed_as_before() {
    let mut b = question(json!(null));
    b.as_object_mut().unwrap().remove("space");
    let p = pushes_of("question", b).await;
    assert_eq!(p[0]["aps"]["alert"]["body"], "ORCH-1 · Which day?");
}

#[tokio::test]
async fn a_space_name_that_is_not_clean_is_left_out_of_the_push() {
    for bad in [
        json!({"id": "s_trip27", "name": "Trip\u{202e}2027"}),
        json!({"id": "s_trip27", "name": "Trip\u{200b}2027"}),
        json!({"id": "s_trip27", "name": "   "}),
    ] {
        let p = pushes_of("question", question(bad.clone())).await;
        assert_eq!(p[0]["aps"]["alert"]["body"], "ORCH-1 · Which day?", "{bad}");
    }
}

#[tokio::test]
async fn a_space_against_the_contract_is_refused_and_never_pushed() {
    for bad in [
        json!({"id": "s_trip27", "name": "World\nTrip"}),
        json!({"id": "s_trip27", "name": "x".repeat(81)}),
        json!({"id": "s_trip27", "name": 7}),
        json!({"id": "trip", "name": "World Trip 2027"}),
        json!({"id": "s_trip27", "name": "World Trip 2027", "goal": "See it all"}),
        json!("World Trip 2027"),
    ] {
        let (s, p) = send("question", question(bad.clone())).await;
        assert_eq!((s, p.len()), (422, 0), "{bad}");
    }
}

#[tokio::test]
async fn a_text_never_starts_with_a_space_name() {
    let p = pushes_of(
        "text",
        json!({"text": "Done", "update": {"kind": "result", "title": "Demo"},
            "space": {"id": "s_trip27", "name": "World Trip 2027"}}),
    )
    .await;
    assert_eq!(p[0]["aps"]["alert"]["body"], "ORCH-1 · Demo: Done");
}
