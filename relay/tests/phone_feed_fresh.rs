//! ORCH-3183 (owner, 5 Dec: "notifications without messages, opening them goes to no chat, no fresh data for some
//! workspaces"). Two relay parts of it:
//! - a push of an item to `person` carries the workspace's signed envelope when the message holds nothing beyond
//!   its summary (§4.6), so the phone can show the words; otherwise it stays without (never details or links);
//! - a workspace that still sends the phones on the old path (v1 to `phones` or one phone) is named as needing an
//!   update on the admin page and on the phone; its first item on the one feed clears that.
mod common;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use common::*;
use ed25519_dalek::{Signer, SigningKey};
use serde_json::{json, Value};

const AT: &str = "2026-12-05T17:05:00Z";

fn b64(b: &[u8]) -> String {
    URL_SAFE_NO_PAD.encode(b)
}

/// `m` with an envelope over its own bytes (what msgtrust.seal_v2 does).
fn sealed(k: &SigningKey, m: &Value) -> Value {
    let signed = serde_json::to_vec(m).unwrap();
    let sig = k.sign(&orch_relay::msgsig::signature_input("msg", &signed));
    let mut out = m.clone();
    out["envelope"] = json!({"sig_v": 1, "key_id": orch_relay::msgsig::key_id(k.verifying_key().as_bytes()),
        "signed": b64(&signed), "sig": b64(&sig.to_bytes())});
    out
}

fn to_person(from: &Ws, kind: &str, subtype: &str, extra: Value) -> Value {
    let mut m = json!({"schema": "orch.msg/2", "id": mid(), "from": from.id, "to": "person",
        "chat": "c_0123456789abcdef", "created_at": AT, "kind": kind, "subtype": subtype,
        "ticket": {"id": "t_3yzx68", "key": "PER-8", "owner": from.id}});
    for (k, v) in extra.as_object().unwrap() {
        m[k] = v.clone();
    }
    m
}

async fn signed_ws_with_phone(t: &T) -> (Ws, SigningKey, (String, String)) {
    let a = t.add_ws("Personal").await;
    let k = SigningKey::from_bytes(&[31; 32]);
    let (s, v) = t
        .call(
            &a,
            "PUT",
            "/v1/me/signing-key",
            Some(json!({"alg": "ed25519", "public_key": b64(k.verifying_key().as_bytes())})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let p = t.pair_phone(&[&a]).await;
    let body = json!({"apns_token": "ef".repeat(32), "sandbox": true});
    assert_eq!(
        t.phone(&p, "POST", "/v1/phone/push", Some(body)).await.0,
        204
    );
    (a, k, p)
}

#[tokio::test]
async fn a_signed_summary_only_push_carries_its_envelope_and_one_with_details_does_not() {
    let t = start().await;
    let (a, k, _) = signed_ws_with_phone(&t).await;
    let short = sealed(
        &k,
        &to_person(
            &a,
            "message",
            "note",
            json!({"summary": "Booked the train for Monday."}),
        ),
    );
    let (s, v) = t
        .call(&a, "POST", "/v1/messages", Some(short.clone()))
        .await;
    assert_eq!(s, 201, "{v}");
    let long = sealed(
        &k,
        &to_person(
            &a,
            "request",
            "question",
            json!({"summary": "Which hotel?", "details": "the private part of the plan",
                "request": {"options": [{"id": "a", "label": "Hotel A"}, {"id": "b", "label": "Hotel B"}],
                    "respondents": ["human:owner"], "question_id": "q1"}}),
        ),
    );
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(long.clone())).await;
    assert_eq!(s, 201, "{v}");
    let sent = t.push.sent.lock().unwrap().clone();
    assert_eq!(sent.len(), 2, "{sent:?}");
    let (p1, p2) = (&sent[0].2, &sent[1].2);
    assert_eq!(p1["text_id"], short["id"]);
    assert_eq!(
        p1["envelope"], short["envelope"],
        "the phone checks the words itself"
    );
    assert_eq!(p1["aps"]["mutable-content"], 1);
    assert_eq!(p1["workspace"], a.id.as_str());
    assert_eq!(p1["ticket"], "t_3yzx68");
    assert_eq!(p2["message_id"], long["id"]);
    assert!(
        p2.get("envelope").is_none(),
        "details never leave in a push (§4.6): {p2}"
    );
    assert!(!p2.to_string().contains("private part"), "{p2}");
}

async fn outdated(t: &T, a: &Ws, p: &(String, String)) -> (Value, Value) {
    let (s, v) = t.phone(p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(s, 200, "{v}");
    let on_phone = v["items"][0]["outdated"].clone();
    let (s, v) = t.admin_json("GET", "/admin/api/workspaces", None).await;
    assert_eq!(s, 200, "{v}");
    let row = v["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|w| w["id"] == a.id.as_str())
        .unwrap()
        .clone();
    (on_phone, row["phone_outdated"].clone())
}

#[tokio::test]
async fn a_workspace_on_the_old_phone_path_is_named_until_it_sends_on_the_feed() {
    let t = start().await;
    let (a, _, p) = signed_ws_with_phone(&t).await;
    assert_eq!(outdated(&t, &a, &p).await, (json!(false), json!(false)));
    // an older orch: its results still go as v1 texts to `phones`
    let (s, v) = t
        .send(&a, "phones", "text", json!({"text": "Done: the old way"}))
        .await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(outdated(&t, &a, &p).await, (json!(true), json!(true)));
    // after `orch update` it sends the person once on the one feed
    let m = to_person(
        &a,
        "message",
        "note",
        json!({"summary": "Hello from the new path"}),
    );
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(outdated(&t, &a, &p).await, (json!(false), json!(false)));
}
