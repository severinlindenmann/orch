//! ORCH-5809: a message with more than its summary is pushed with the workspace's signed copy of its words.
//! The vectors are replayed by the workspace too (contracts/vectors/push-copy-v1.json).

use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use orch_relay::msgv2::{add_push_copy, push_form};
use orch_relay::phone::{add_signed, message_may_ride};
use serde_json::{json, Value};

fn envelope(signed: &Value) -> Value {
    json!({"sig_v": 1, "key_id": "k", "signed": URL_SAFE_NO_PAD.encode(signed.to_string()), "sig": "x"})
}

fn cases() -> Vec<Value> {
    let v: Value =
        serde_json::from_str(include_str!("../../contracts/vectors/push-copy-v1.json")).unwrap();
    v["cases"].as_array().unwrap().clone()
}

/// The push of a signed `message` whose workspace sent `copy` beside it, as APNs gets it.
fn pushed(message: &Value, copy: &Value) -> Value {
    let mut m = message.clone();
    m["envelope"] = envelope(message);
    let mut q = push_form(&m).expect("pushed");
    add_push_copy(&mut q, &m, Some(&envelope(copy)));
    let mut payload = json!({"aps": {"alert": {"title": "Dev", "body": "x"}}});
    add_signed(&mut payload, &q);
    payload
}

#[test]
fn every_kind_with_details_carries_the_signed_words_and_never_the_details() {
    for c in cases() {
        let name = c["name"].as_str().unwrap();
        let p = pushed(&c["message"], &c["copy"]);
        assert_eq!(p["envelope"], envelope(&c["copy"]), "{name}");
        let details = c["message"]["details"].as_str().unwrap();
        assert!(!c["copy"].to_string().contains(details), "{name}");
    }
}

#[test]
fn a_copy_that_says_more_or_something_else_stays_out() {
    let c = cases().remove(3);
    let (m, copy) = (&c["message"], &c["copy"]);
    for (field, value) in [
        ("summary", json!("Other words")),
        ("details", m["details"].clone()),
        ("update_title", json!("Failed")),
        ("id", json!("m_zzzzzzzzzzzzzzzz")),
        ("schema", json!("orch.msg/2")),
    ] {
        let mut other = copy.clone();
        other[field] = value;
        assert!(pushed(m, &other).get("envelope").is_none(), "{field}");
    }
}

#[test]
fn a_copy_with_a_link_that_may_hold_a_key_stays_out() {
    let mut c = cases().remove(0);
    let words = "Open https://publish.example.org/f/x#k=Kk9Kk9Kk9Kk9";
    c["message"]["summary"] = words.into();
    c["copy"]["summary"] = words.into();
    assert!(!message_may_ride(c["copy"].to_string().as_bytes()));
    assert!(pushed(&c["message"], &c["copy"]).get("envelope").is_none());
}
