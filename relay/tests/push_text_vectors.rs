//! Replays contracts/vectors/push-text-v1.json (ORCH-3692): a push to the person's own phone never carries a
//! whole link's view token or file key, neither in `aps.alert.body` nor in the envelope the phone reads.
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use orch_relay::phone::{add_signed, envelope_may_ride, push_words};
use serde_json::{json, Value};

fn vectors() -> Value {
    serde_json::from_str(include_str!("../../contracts/vectors/push-text-v1.json")).unwrap()
}

fn envelope_of(c: &Value) -> Value {
    let bytes = match c["signed_raw"].as_str() {
        Some(raw) => raw.as_bytes().to_vec(),
        None => serde_json::to_vec(&c["signed"]).unwrap(),
    };
    json!({"sig_v": 1, "key_id": "0123456789abcdef", "signed": URL_SAFE_NO_PAD.encode(bytes),
        "sig": "B".repeat(86)})
}

#[test]
fn words() {
    let v = vectors();
    let cases = v["words"].as_array().unwrap();
    assert!(cases.len() >= 10);
    for c in cases {
        let name = c["name"].as_str().unwrap();
        assert_eq!(
            push_words(c["text"].as_str().unwrap()),
            c["push"].as_str().unwrap(),
            "{name}"
        );
    }
}

#[test]
fn envelope() {
    let v = vectors();
    for c in v["envelope"].as_array().unwrap() {
        let name = c["name"].as_str().unwrap();
        let env = envelope_of(c);
        let ride = c["ride"].as_bool().unwrap();
        assert_eq!(envelope_may_ride(&env), ride, "{name}");
        let mut p = json!({"aps": {"alert": {"title": "Dev", "body": "x"}}, "type": "text"});
        add_signed(&mut p, &json!({"type": "text", "envelope": env}));
        assert_eq!(p.get("envelope").is_some(), ride, "{name}: add_signed");
        assert_eq!(
            p["aps"]["mutable-content"], 1,
            "{name}: the phone still checks"
        );
    }
}
