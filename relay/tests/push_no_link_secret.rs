//! ORCH-3692: a text to the person's own phone holds whole links (A1, ORCH-3539: the app view token and the
//! file key `#k=`). The push the relay hands to Apple carries neither, also not in a 120-character first line.
mod common;
use common::*;
use serde_json::{json, Value};

const TOKEN: &str = "apv_Pz4Pz4Pz4Pz4Pz4Pz4Pz4q";
const KEY: &str = "Kk9Kk9Kk9Kk9Kk9Kk9Kk9Kk9";

/// The one push a text to a fresh relay's paired phone gives (one per case: the push budget is 1 in 10 s).
async fn push_of(text: &str, kind: &str) -> Value {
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
    let m = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": p.0, "type": "text",
        "created_at": "2026-12-13T08:00:00Z", "ticket": "t_aaaaaa", "key": "ORCH-1",
        "body": {"text": text, "update": {"kind": kind, "title": "Demo"}}});
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    let sent = t.push.sent.lock().unwrap();
    assert_eq!(sent.len(), 1);
    sent[0].2.clone()
}

fn assert_clean(payload: &Value) {
    let raw = payload.to_string();
    assert!(!raw.contains(TOKEN) && !raw.contains("apv_"), "{raw}");
    assert!(!raw.contains(KEY) && !raw.contains("#k="), "{raw}");
}

#[tokio::test]
async fn a_planted_view_token_never_reaches_the_push() {
    // the repro of the ticket: an update whose first line is the whole link
    let p = push_of(
        &format!(
            "Page ready: https://publish.example.org/a/demo/?token={TOKEN} with the view token"
        ),
        "result",
    )
    .await;
    assert_eq!(
        p["aps"]["alert"]["body"],
        "ORCH-1 · Demo: Page ready: link with the view token"
    );
    assert_clean(&p);
}

#[tokio::test]
async fn a_planted_file_key_never_reaches_the_push() {
    let p = push_of(
        &format!("File https://publish.example.org/f/AbCdEf12#k={KEY}\nmore"),
        "failure",
    )
    .await;
    assert_eq!(p["aps"]["alert"]["body"], "ORCH-1 · Demo: File link");
    assert_clean(&p);
}
