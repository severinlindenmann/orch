//! Extra takes of a new topic (ORCH-3546, contracts/relay-api.md "Extra takes of a new topic"): a phone sends one
//! more take with `join: true` and `reply_to` = its own new-topic text before the workspace acked it. The relay
//! stores {join} in the body and keeps `reply_to`; any other reply_to is refused, and a workspace can never send it.
mod common;
use common::*;
use serde_json::json;

const FIRST: &str = "3d2c1b0a-9e8f-4a7b-8c6d-5e4f3a2b1c0d";
const TAKE: &str = "4e3d2c1b-0a9f-4b8c-9d7e-6f5a4b3c2d1e";

#[tokio::test]
async fn a_take_of_a_pending_new_topic_reaches_the_workspace_with_join_and_reply_to() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let (s, first) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": w.id, "client_id": FIRST, "text": "Fix the fence"})),
        )
        .await;
    assert_eq!(s, 201, "{first}");
    let (s, take) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": w.id, "client_id": TAKE, "text": "and the hinge", "reply_to": first["id"], "join": true})),
        )
        .await;
    assert_eq!(s, 201, "{take}");
    let got = t.inbox(&w).await;
    let m = got
        .iter()
        .find(|m| m["id"] == take["id"])
        .expect("the take is in the workspace's inbox");
    assert_eq!(m["reply_to"], first["id"]);
    assert!(m.get("ticket").is_none_or(|v| v.is_null()), "{m}");
    assert_eq!(
        m["body"],
        json!({"client_id": TAKE, "text": "and the hinge", "join": true})
    );
}

#[tokio::test]
async fn a_take_that_names_no_own_new_topic_is_refused() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let (_, in_ticket) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": w.id, "client_id": FIRST, "text": "on a ticket", "ticket": "t_q3sum1"})),
        )
        .await;
    let (_, general) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": w.id, "client_id": "5f4e3d2c-1b0a-4c9d-8e7f-6a5b4c3d2e1f", "text": "hi", "general": true})),
        )
        .await;
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": w.id, "client_id": TAKE, "text": "x", "join": true, "reply_to": general["id"]})),
        )
        .await;
    assert_eq!(s, 422, "a General text is no new topic: {v}");
    for (why, body) in [
        (
            "no reply_to",
            json!({"to": w.id, "client_id": TAKE, "text": "x", "join": true}),
        ),
        (
            "reply_to a text with a ticket",
            json!({"to": w.id, "client_id": TAKE, "text": "x", "join": true, "reply_to": in_ticket["id"]}),
        ),
        (
            "with a ticket",
            json!({"to": w.id, "client_id": TAKE, "text": "x", "join": true, "reply_to": in_ticket["id"], "ticket": "t_q3sum1"}),
        ),
        (
            "general",
            json!({"to": w.id, "client_id": TAKE, "text": "x", "join": true, "reply_to": in_ticket["id"], "general": true}),
        ),
        (
            "false",
            json!({"to": w.id, "client_id": TAKE, "text": "x", "join": false, "reply_to": in_ticket["id"]}),
        ),
    ] {
        let (s, v) = t.phone(&p, "POST", "/v1/phone/send", Some(body)).await;
        assert_eq!(s, 422, "{why}: {v}");
    }
}

#[tokio::test]
async fn a_workspace_cannot_send_join() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let msg = json!({"schema": "orch.msg/1", "id": mid(), "from": w.id, "to": p.0, "type": "text",
        "reply_to": "m_0000000000000000", "created_at": "2026-12-16T10:00:00Z", "body": {"text": "hi", "join": true}});
    let (s, v) = t.call(&w, "POST", "/v1/messages", Some(msg)).await;
    assert_eq!(s, 422, "{v}");
}
