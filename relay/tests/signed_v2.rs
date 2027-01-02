//! ORCH-2743: an `orch.msg/2` message from a workspace (a read mark, a command's state to the phones) is signed
//! like every v1 message (msgsig.md, Signed v2 messages). With "signed messages only" on, release 56 refused
//! every read mark as "The message is not signed." because a v2 message could not carry an envelope at all. The
//! relay faces the outside: every way around the check is refused here.
mod common;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use common::*;
use ed25519_dalek::{Signer, SigningKey};
use serde_json::{json, Value};

const AT: &str = "2026-12-02T08:02:10Z";

fn b64(b: &[u8]) -> String {
    URL_SAFE_NO_PAD.encode(b)
}

fn envelope(k: &SigningKey, signed: &[u8]) -> Value {
    let sig = k.sign(&orch_relay::msgsig::signature_input("msg", signed));
    json!({"sig_v": 1, "key_id": orch_relay::msgsig::key_id(k.verifying_key().as_bytes()),
        "signed": b64(signed), "sig": b64(&sig.to_bytes())})
}

/// A read mark to the phones, as chatstate.py sends it.
fn read_mark(from: &Ws, up_to: i64) -> Value {
    json!({"schema": "orch.msg/2", "id": mid(), "from": from.id, "to": "phones", "chat": "c_secondserver0001",
        "ticket": {"id": "t_nm391q", "key": "ORCH-2535", "owner": from.id}, "created_at": AT,
        "kind": "state", "subtype": "read",
        "state": {"reader": "human:workspace", "read_up_to": up_to, "at": AT}})
}

/// `m` with an envelope over its own bytes (what msgtrust.seal_v2 does).
fn sealed(k: &SigningKey, m: &Value) -> Value {
    let signed = serde_json::to_vec(m).unwrap();
    let mut out = m.clone();
    out["envelope"] = envelope(k, &signed);
    out
}

async fn setup(strict: bool) -> (T, Ws, SigningKey, (String, String)) {
    let t = start().await;
    let a = t.add_ws("Severin").await;
    let k = SigningKey::from_bytes(&[23; 32]);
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
    let (s, v) = t
        .phone(
            &p,
            "PATCH",
            "/v1/phone/settings",
            Some(json!({"msg": {"versions": [1, 2]}})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    if strict {
        let (s, _) = t
            .admin_json(
                "PUT",
                "/admin/api/signing-keys/settings",
                Some(json!({"require_signed": true})),
            )
            .await;
        assert_eq!(s, 200);
    }
    (t, a, k, p)
}

async fn post(t: &T, w: &Ws, m: &Value) -> (u16, Value) {
    t.call(w, "POST", "/v1/messages", Some(m.clone())).await
}

fn code(v: &Value) -> &str {
    v["error"].as_str().unwrap_or("")
}

async fn phone_items(t: &T, p: &(String, String)) -> Vec<Value> {
    let (s, v) = t.phone(p, "GET", "/v1/phone/items", None).await;
    assert_eq!(s, 200, "{v}");
    v["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["message"].clone())
        .collect()
}

#[tokio::test]
async fn with_signed_only_on_a_signed_read_mark_reaches_the_phone_and_an_unsigned_one_is_refused() {
    let (t, a, k, p) = setup(true).await;
    let plain = read_mark(&a, 2);
    let (s, v) = post(&t, &a, &plain).await;
    assert_eq!((s, code(&v)), (422, "missing_signature"), "{v}");
    assert_eq!(v["message"], "The message is not signed.");
    let m = sealed(&k, &read_mark(&a, 3));
    let (s, v) = post(&t, &a, &m).await;
    assert_eq!(s, 201, "{v}");
    let got = phone_items(&t, &p).await;
    assert_eq!(got.len(), 1);
    assert_eq!(got[0]["id"], m["id"]);
    assert_eq!(got[0]["state"]["read_up_to"], 3);
    assert_eq!(got[0]["envelope"], m["envelope"], "handed on unchanged");
}

#[tokio::test]
async fn with_signed_only_off_both_go_and_a_signed_one_is_still_checked() {
    let (t, a, k, _) = setup(false).await;
    assert_eq!(post(&t, &a, &read_mark(&a, 1)).await.0, 201);
    assert_eq!(post(&t, &a, &sealed(&k, &read_mark(&a, 2))).await.0, 201);
    let mut bad = sealed(&k, &read_mark(&a, 3));
    bad["state"]["read_up_to"] = 9.into();
    let (s, v) = post(&t, &a, &bad).await;
    assert_eq!((s, code(&v)), (422, "signed_mismatch"), "{v}");
}

#[tokio::test]
async fn a_wrong_key_a_bad_signature_or_another_message_is_refused() {
    let (t, a, k, _) = setup(true).await;
    // another key than the registered one
    let other = SigningKey::from_bytes(&[24; 32]);
    let (s, v) = post(&t, &a, &sealed(&other, &read_mark(&a, 1))).await;
    assert_eq!((s, code(&v)), (422, "unknown_key"), "{v}");
    // the registered key id with a signature that does not match
    let mut m = sealed(&k, &read_mark(&a, 1));
    m["envelope"]["sig"] = b64(&[7u8; 64]).into();
    let (s, v) = post(&t, &a, &m).await;
    assert_eq!((s, code(&v)), (422, "bad_signature"), "{v}");
    // the outer message says more than the signed bytes
    let mut m = sealed(&k, &read_mark(&a, 1));
    m["summary"] = "extra".into();
    let (s, v) = post(&t, &a, &m).await;
    assert_eq!((s, code(&v)), (422, "signed_mismatch"), "{v}");
    // the outer message leaves out a signed field
    let mut m = sealed(&k, &read_mark(&a, 1));
    m.as_object_mut().unwrap().remove("ticket");
    let (s, v) = post(&t, &a, &m).await;
    assert_eq!((s, code(&v)), (422, "signed_mismatch"), "{v}");
    // a number of another type (1.0 is not 1)
    let mut outer = read_mark(&a, 1);
    let signed = serde_json::to_vec(&outer).unwrap();
    outer["state"]["read_up_to"] = json!(1.0);
    outer["envelope"] = envelope(&k, &signed);
    let (s, v) = post(&t, &a, &outer).await;
    assert_eq!(s, 422, "{v}");
}

#[tokio::test]
async fn signed_bytes_of_another_sender_or_format_are_refused() {
    let (t, a, k, _) = setup(true).await;
    let b = t.add_ws("Pilatus").await;
    // signed `from` is another workspace (the outer one too: the relay's sign-in check comes first)
    let mut m = read_mark(&a, 1);
    m["from"] = b.id.clone().into();
    m["ticket"]["owner"] = b.id.clone().into();
    let signed = serde_json::to_vec(&m).unwrap();
    let mut outer = m.clone();
    outer["from"] = a.id.clone().into();
    outer["envelope"] = envelope(&k, &signed);
    let (s, v) = post(&t, &a, &outer).await;
    assert!(s == 403 || s == 422, "{s} {v}");
    // a v1 signed object under a v2 message: the formats never stand in for each other
    let m = read_mark(&a, 1);
    let v1 = serde_json::to_vec(
        &json!({"v": 1, "id": m["id"], "from": a.id, "to": "phones", "type": "text",
        "created_ms": 1_796_000_000_000i64, "origin": "helper", "body": {"text": "hi"}}),
    )
    .unwrap();
    let mut outer = m.clone();
    outer["envelope"] = envelope(&k, &v1);
    let (s, v) = post(&t, &a, &outer).await;
    assert_eq!((s, code(&v)), (422, "bad_field"), "{v}");
    // and v2 signed bytes under a v1 text are refused by the v1 field rules
    let m2 = read_mark(&a, 1);
    let outer = json!({"schema": "orch.msg/1", "id": m2["id"], "from": a.id, "to": "phones", "type": "text",
        "created_at": AT, "body": {"text": "hi"}, "envelope": envelope(&k, &serde_json::to_vec(&m2).unwrap())});
    let (s, v) = post(&t, &a, &outer).await;
    assert_eq!(s, 422, "{v}");
}

#[tokio::test]
async fn a_retry_is_a_duplicate_and_the_same_id_with_other_bytes_is_refused() {
    let (t, a, k, p) = setup(true).await;
    let m = sealed(&k, &read_mark(&a, 2));
    assert_eq!(post(&t, &a, &m).await.0, 201);
    let (s, v) = post(&t, &a, &m).await;
    assert_eq!((s, v["duplicate"].as_bool()), (200, Some(true)), "{v}");
    let mut other = read_mark(&a, 5);
    other["id"] = m["id"].clone();
    let (s, v) = post(&t, &a, &sealed(&k, &other)).await;
    assert_eq!(s, 409, "{v}");
    assert_eq!(phone_items(&t, &p).await.len(), 1);
}

#[tokio::test]
async fn a_workspace_without_a_key_cannot_send_signed_or_unsigned_with_signed_only_on() {
    let (t, _, k, _) = setup(true).await;
    let b = t.add_ws("Keyless").await;
    let (s, v) = post(&t, &b, &read_mark(&b, 1)).await;
    assert_eq!((s, code(&v)), (422, "missing_signature"), "{v}");
    let (s, v) = post(&t, &b, &sealed(&k, &read_mark(&b, 1))).await;
    assert_eq!((s, code(&v)), (422, "unknown_key"), "{v}");
}

/// ORCH-7021: live words go through the same check as a message.
#[tokio::test]
async fn live_words_without_an_envelope_are_refused_too() {
    let (t, a, _k, p) = setup(true).await;
    let m = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": p.0, "type": "text",
        "reply_to": mid(), "created_at": AT,
        "body": {"text": "Two are open.", "general": true, "live": {"n": 1}}});
    let (s, v) = t.call(&a, "POST", "/v1/live-words", Some(m)).await;
    assert_eq!(
        (s, v["error"].as_str()),
        (422, Some("missing_signature")),
        "{v}"
    );
}
