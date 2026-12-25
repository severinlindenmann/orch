//! Load on open (ORCH-3541, contracts/relay-api.md "Load on open"): a phone asks the ticket's workspace for its full
//! page with `POST /v1/phone/send` {to, ticket, load: true}; the relay stores {load, client_id} as the body and
//! hands it to the workspace. Nothing else rides along, and a workspace can never send `load`.
mod common;
use common::*;
use serde_json::json;

const OTHER: &str = "3d2c1b0a-9e8f-4a7b-8c6d-5e4f3a2b1c0e";
const CID: &str = "3d2c1b0a-9e8f-4a7b-8c6d-5e4f3a2b1c0d";

#[tokio::test]
async fn a_phone_load_reaches_the_workspace_with_only_ticket_and_load() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": w.id, "client_id": CID, "ticket": "t_q3sum1", "load": true})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let got = t.inbox(&w).await;
    let m = got
        .iter()
        .find(|m| m["id"] == v["id"])
        .expect("the load is in the workspace's inbox");
    assert_eq!(m["ticket"], "t_q3sum1");
    assert_eq!(m["body"], json!({"client_id": CID, "load": true}));
}

#[tokio::test]
async fn a_load_with_anything_else_or_without_a_ticket_is_refused() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    for (why, body) in [
        (
            "no ticket",
            json!({"to": w.id, "client_id": CID, "load": true}),
        ),
        (
            "with text",
            json!({"to": w.id, "client_id": CID, "ticket": "t_q3sum1", "load": true, "text": "hi"}),
        ),
        (
            "false",
            json!({"to": w.id, "client_id": CID, "ticket": "t_q3sum1", "load": false}),
        ),
        (
            "general",
            json!({"to": w.id, "client_id": CID, "ticket": "t_q3sum1", "load": true, "general": true}),
        ),
    ] {
        let (s, v) = t.phone(&p, "POST", "/v1/phone/send", Some(body)).await;
        assert_eq!(s, 422, "{why}: {v}");
    }
}

#[tokio::test]
async fn a_workspace_never_sends_load() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let msg = json!({"schema": "orch.msg/1", "id": mid(), "from": w.id, "to": p.0, "type": "text",
        "ticket": "t_q3sum1", "created_at": "2026-12-09T10:00:00Z", "body": {"load": true}});
    let (s, v) = t.call(&w, "POST", "/v1/messages", Some(msg)).await;
    assert_eq!(s, 422, "{v}");
}

#[tokio::test]
async fn a_tapped_file_rides_beside_load_and_never_alone() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let file = json!({"name": "start-page-390.png", "at": "2026-12-25T09:00:00Z"});
    let ask = json!({"to": w.id, "client_id": CID, "ticket": "t_q3sum1", "load": true, "load_file": file});
    let (s, v) = t.phone(&p, "POST", "/v1/phone/send", Some(ask)).await;
    assert_eq!(s, 201, "{v}");
    let got = t.inbox(&w).await;
    let m = got.iter().find(|m| m["id"] == v["id"]).unwrap();
    assert_eq!(
        m["body"],
        json!({"client_id": CID, "load": true, "load_file": file})
    );
    for (why, body) in [
        (
            "without load",
            json!({"to": w.id, "client_id": OTHER, "ticket": "t_q3sum1", "load_file": file}),
        ),
        (
            "beside a text",
            json!({"to": w.id, "client_id": OTHER, "ticket": "t_q3sum1", "text": "hi", "load_file": file}),
        ),
        (
            "a path",
            json!({"to": w.id, "client_id": OTHER, "ticket": "t_q3sum1", "load": true, "load_file": {"name": "a", "path": "/a"}}),
        ),
    ] {
        let (s, v) = t.phone(&p, "POST", "/v1/phone/send", Some(body)).await;
        assert_eq!(s, 422, "{why}: {v}");
    }
    let msg = json!({"schema": "orch.msg/1", "id": mid(), "from": w.id, "to": p.0, "type": "text",
        "ticket": "t_q3sum1", "created_at": "2026-12-25T09:00:00Z", "body": {"text": "x", "load_file": file}});
    let (s, v) = t.call(&w, "POST", "/v1/messages", Some(msg)).await;
    assert_eq!(s, 422, "a workspace never sends it: {v}");
}
