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

fn groups() -> Vec<Value> {
    let v: Value =
        serde_json::from_str(include_str!("../../contracts/vectors/push-copy-v1.json")).unwrap();
    v["groups"].as_array().unwrap().clone()
}

/// The envelope that rides for `copy` beside `message`: of its push, or of the news of its ticket.
fn rides(message: &Value, copy: &Value) -> Option<Value> {
    let mut m = message.clone();
    m["envelope"] = envelope(message);
    let mut q = push_form(&m).unwrap_or_else(|| json!({"id": m["id"], "type": "text"}));
    add_push_copy(&mut q, &m, Some(&envelope(copy)));
    q.get("envelope").cloned()
}

/// ORCH-6914: the writer and the group ride only as the message says them, and a workspace that does not know
/// the field yet is pushed as before.
#[test]
fn a_groups_copy_names_the_writer_only_as_the_message_does() {
    for c in groups() {
        let (name, m, copy) = (&c["name"], &c["message"], &c["copy"]);
        assert_eq!(rides(m, copy), Some(envelope(copy)), "{name}");
        if c["older"].is_object() {
            assert_eq!(rides(m, &c["older"]), Some(envelope(&c["older"])), "{name}");
        } else {
            // a ticket page: names alone, never a word of its lines, and nothing without names
            let mut more = copy.clone();
            more["summary"] = "We bring four lamps".into();
            assert_eq!(rides(m, &more), None, "{name}");
            let mut none = copy.clone();
            none.as_object_mut().unwrap().remove("group");
            assert_eq!(rides(m, &none), None, "{name}");
        }
        for (field, value) in [
            ("title", "Pay this bill"),
            ("ws", "ws_other00001"),
            ("name", "Your bank"),
        ] {
            let mut other = copy.clone();
            other["group"][field] = value.into();
            assert_eq!(rides(m, &other), None, "{name}: {field}");
        }
    }
}

#[test]
fn a_message_of_no_group_never_names_one() {
    let c = cases().remove(0);
    let mut copy = c["copy"].clone();
    copy["group"] = groups()[0]["copy"]["group"].clone();
    assert_eq!(rides(&c["message"], &copy), None);
}
