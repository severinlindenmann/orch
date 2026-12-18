//! Share into the Inbox (ORCH-4004, contracts/relay-api.md "Share into the Inbox"): a phone hands what the person
//! shared from another app (files, words, a voice note) to a workspace with `POST /v1/phone/send` {to, drop: true,
//! attachments | text | voice, optionally ticket}. The relay copies {drop} into the body; nothing like general,
//! reply_to, move, load, join, feedback, team, human_review or location rides along.
mod common;
use common::*;
use serde_json::{json, Value};

type P = (String, String);

const CID: &str = "7a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";

async fn upload(t: &T, p: &P, bytes: Vec<u8>, mime: &str) -> (u16, Value) {
    let r = t
        .http
        .post(format!("{}/v1/phone/blobs", t.base))
        .header("X-Orch-Phone", &p.0)
        .header("Authorization", format!("Bearer {}", p.1))
        .header("Content-Type", mime)
        .body(bytes)
        .send()
        .await
        .unwrap();
    (r.status().as_u16(), r.json().await.unwrap_or(Value::Null))
}

#[tokio::test]
async fn a_share_reaches_the_workspace_with_drop_files_words_and_the_picked_ticket() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    // a PDF and a voice memo: the relay keeps any file as it is
    let (s, pdf) = upload(&t, &p, b"%PDF-1.7 offer".to_vec(), "application/pdf").await;
    assert_eq!(s, 201, "{pdf}");
    let (s, m4a) = upload(&t, &p, vec![7u8; 300], "audio/mp4").await;
    assert_eq!(s, 201, "{m4a}");
    let atts = json!([
        {"blob_id": pdf["blob_id"], "kind": "file", "name": "Offer Meier.pdf", "size": 14, "mime": "application/pdf"},
        {"blob_id": m4a["blob_id"], "kind": "voice", "name": "Kitchen.m4a", "size": 300, "mime": "audio/mp4"}
    ]);
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(
                json!({"to": w.id, "client_id": CID, "ticket": "t_q3sum1", "drop": true,
                "text": "Kitchen left wall", "attachments": atts}),
            ),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let got = t.inbox(&w).await;
    let m = got
        .iter()
        .find(|m| m["id"] == v["id"])
        .expect("the share is in the workspace's inbox");
    assert_eq!(m["ticket"], "t_q3sum1");
    assert_eq!(m["body"]["drop"], true);
    assert_eq!(m["body"]["text"], "Kitchen left wall");
    assert_eq!(m["body"]["attachments"], atts);
    // only the phone's own words and files: no General, no team, no review choice was added
    let keys: Vec<&String> = m["body"].as_object().unwrap().keys().collect();
    assert_eq!(keys.len(), 4, "{keys:?}");
}

#[tokio::test]
async fn a_share_without_a_ticket_goes_to_the_inbox_only() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": w.id, "client_id": CID, "drop": true, "text": "https://example.org/tiles"})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let got = t.inbox(&w).await;
    let m = got.iter().find(|m| m["id"] == v["id"]).unwrap();
    assert!(m["ticket"].is_null(), "{m}");
    assert_eq!(
        m["body"],
        json!({"client_id": CID, "drop": true, "text": "https://example.org/tiles"})
    );
}

#[tokio::test]
async fn a_share_with_anything_else_is_refused() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let base = || json!({"to": w.id, "client_id": CID, "drop": true, "text": "hi"});
    let with = |k: &str, v: Value| {
        let mut b = base();
        b[k] = v;
        b
    };
    for (why, body) in [
        ("false", with("drop", json!(false))),
        (
            "nothing shared",
            json!({"to": w.id, "client_id": CID, "drop": true}),
        ),
        ("general", with("general", json!(true))),
        ("feedback", with("feedback", json!({"kind": "up"}))),
        ("human review", with("human_review", json!(true))),
        ("load", with("load", json!(true))),
        (
            "location",
            with("location", json!({"lat": 47.0, "lon": 8.3})),
        ),
    ] {
        let (s, v) = t.phone(&p, "POST", "/v1/phone/send", Some(body)).await;
        assert_eq!(s, 422, "{why}: {v}");
    }
}

#[tokio::test]
async fn another_phones_upload_cannot_ride_in_a_share() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let q = t.pair_phone(&[&w]).await;
    let (s, up) = upload(&t, &q, vec![1u8; 50], "image/heic").await;
    assert_eq!(s, 201, "{up}");
    let atts = json!([{"blob_id": up["blob_id"], "kind": "image", "name": "IMG_1.HEIC", "size": 50, "mime": "image/heic"}]);
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": w.id, "client_id": CID, "drop": true, "attachments": atts})),
        )
        .await;
    assert_eq!(s, 404, "{v}");
}

#[tokio::test]
async fn a_workspace_never_sends_drop() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let msg = json!({"schema": "orch.msg/1", "id": mid(), "from": w.id, "to": p.0, "type": "text",
        "created_at": "2026-12-17T10:00:00Z", "body": {"text": "hi", "drop": true}});
    let (s, v) = t.call(&w, "POST", "/v1/messages", Some(msg)).await;
    assert_eq!(s, 422, "{v}");
}
