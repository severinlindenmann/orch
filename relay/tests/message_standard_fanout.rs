//! Relay fan-out (message-standard.md §12): the shared cases (contracts/vectors/message-standard-fanout-v1.json)
//! against the relay's rules (src/fanout.rs). Every list is replayed or named here with the ticket that replays it.

use orch_relay::fanout::*;
use orch_relay::msgv2::validate_schema;
use serde_json::{json, Value};

fn vectors() -> Value {
    serde_json::from_str(include_str!(
        "../../contracts/vectors/message-standard-fanout-v1.json"
    ))
    .unwrap()
}

fn cases(name: &str) -> Vec<Value> {
    vectors()[name].as_array().unwrap().clone()
}

fn label(c: &Value) -> String {
    c["name"].as_str().unwrap_or("?").to_string()
}

/// `world` merged under one case (the case's own keys win), as validate.py does.
fn with_world(c: &Value) -> Value {
    let mut w = vectors()["world"].clone();
    for (k, v) in c.as_object().unwrap() {
        w[k] = v.clone();
    }
    w
}

#[test]
fn every_list_is_replayed() {
    let known = [
        "about",
        "now",
        "world",
        "valid",
        "delivered",
        "invalid",
        "cutover",
        "chat_register",
        "targets",
        "feed",
        "device_key",
        "settle",
        "fold",
        "read",
        "subscriber",
        "next_seq",
        "host_seq",
        // the owning workspace's re-check (ORCH-2833 S7, workspace) is not the relay's part; its ticket replays it
        "recheck",
    ];
    for k in vectors().as_object().unwrap().keys() {
        assert!(
            known.contains(&k.as_str()),
            "new vector list {k}: replay it here"
        );
    }
}

#[test]
fn valid_and_delivered() {
    for c in cases("valid") {
        assert_eq!(
            validate_schema(&c["message"]),
            Ok(()),
            "valid {}",
            label(&c)
        );
        assert_eq!(
            ms_ingress(&c["message"]),
            "ok",
            "valid {} ingress",
            label(&c)
        );
    }
    for c in cases("delivered") {
        assert_eq!(
            validate_schema(&c["message"]),
            Ok(()),
            "delivered {}",
            label(&c)
        );
        assert_eq!(
            ms_ingress(&c["message"]),
            "refused_relay_field",
            "delivered {} is refused from a sender",
            label(&c)
        );
    }
    for c in cases("invalid") {
        assert!(
            validate_schema(&c["message"]).is_err(),
            "invalid {}",
            label(&c)
        );
    }
}

#[test]
fn cutover() {
    for c in cases("cutover") {
        assert_eq!(
            ms_ingress(&c["message"]),
            c["result"],
            "cutover {}",
            label(&c)
        );
    }
}

#[test]
fn chat_register() {
    for c in cases("chat_register") {
        assert_eq!(
            ms_chat_register(&c),
            c["result"],
            "chat_register {}",
            label(&c)
        );
    }
}

#[test]
fn targets() {
    for c in cases("targets") {
        assert_eq!(
            ms_fanout_targets(&with_world(&c)),
            c["result"],
            "targets {}",
            label(&c)
        );
    }
}

#[test]
fn feed() {
    for c in cases("feed") {
        assert_eq!(ms_feed(&with_world(&c)), c["result"], "feed {}", label(&c));
    }
}

#[test]
fn device_key() {
    for c in cases("device_key") {
        assert_eq!(ms_device_key(&c), c["result"], "device_key {}", label(&c));
    }
}

#[test]
fn settle() {
    let keys = vectors()["world"]["device_keys"].clone();
    for c in cases("settle") {
        let mut cc = c.clone();
        cc["devices"] = keys.clone();
        let got = ms_relay_settle(&cc);
        assert_eq!(got, c["result"], "settle {}", label(&c));
        for r in got.as_array().unwrap() {
            if let Some(ev) = r.get("event") {
                let item = &c["item"];
                let m = json!({"schema": "orch.msg/2", "id": "m_0000000000relay1", "from": owner_of(item),
                    "to": item["to"], "chat": item["chat"], "created_at": ev["at"], "kind": "state",
                    "subtype": "item", "state": ev, "relay": r["relay"]});
                assert_eq!(validate_schema(&m), Ok(()), "settle {} event", label(&c));
            }
        }
    }
}

#[test]
fn fold() {
    for c in cases("fold") {
        let got = ms_fold_relay(c["events"].as_array().unwrap());
        for (k, v) in c["result"].as_object().unwrap() {
            assert_eq!(&got[k], v, "fold {} {k}", label(&c));
        }
    }
}

#[test]
fn read_marks() {
    let w = vectors()["world"].clone();
    for c in cases("read") {
        let mut cc = c.clone();
        cc["devices"] = w["device_keys"].clone();
        cc["chats"] = w["chats"].clone();
        cc["conversations"] = w["conversations"].clone();
        assert_eq!(ms_read_marks(&cc), c["result"], "read {}", label(&c));
    }
}

#[test]
fn subscriber_events() {
    // §12.7 (ORCH-2831 S5): the reduced event, or none
    for c in cases("subscriber") {
        assert_eq!(ms_sub_event(&c), c["event"], "{}", label(&c));
    }
}

#[test]
fn next_seq() {
    for c in cases("next_seq") {
        assert_eq!(
            ms_next_seq(&c),
            c["result"].as_i64().unwrap(),
            "next_seq {}",
            label(&c)
        );
    }
}

#[test]
fn host_seq() {
    for c in cases("host_seq") {
        assert_eq!(ms_host_seq(&c), c["result"], "host_seq {}", label(&c));
        if c["result"] == "ok" {
            assert!(
                validate_schema(&c["message"]).is_ok(),
                "host_seq {} is valid",
                label(&c)
            );
        }
    }
}
