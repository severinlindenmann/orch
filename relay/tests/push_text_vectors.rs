//! Replays contracts/vectors/push-text-v1.json (ORCH-3692): a push to the person's own phone never carries a
//! whole link's view token or file key, neither in `aps.alert.body` nor in the envelope the phone reads.
use orch_relay::phone::{message_may_ride, push_words};
use serde_json::Value;

fn vectors() -> Value {
    serde_json::from_str(include_str!("../../contracts/vectors/push-text-v1.json")).unwrap()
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
        let bytes = match c["message_raw"].as_str() {
            Some(raw) => raw.as_bytes().to_vec(),
            None => serde_json::to_vec(&c["message"]).unwrap(),
        };
        assert_eq!(
            message_may_ride(&bytes),
            c["ride"].as_bool().unwrap(),
            "{name}"
        );
    }
}
