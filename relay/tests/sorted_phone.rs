//! Sorted for you on the phone (ORCH-3430, contracts/relay-api.md "Sorted for you on the phone"): replays every
//! `relay` entry of contracts/vectors/sorted-phone-v1.json against the relay itself, in order.
mod common;
use common::*;
use serde_json::{json, Value};
use std::collections::HashMap;

fn vectors() -> Value {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../contracts/vectors/sorted-phone-v1.json");
    serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}

/// Vector ids and addresses -> the ones this relay gave out.
fn swap(v: &Value, ids: &HashMap<String, String>) -> Value {
    match v {
        Value::String(s) => json!(ids.get(s).cloned().unwrap_or_else(|| s.clone())),
        Value::Array(a) => a.iter().map(|x| swap(x, ids)).collect(),
        Value::Object(o) => {
            Value::Object(o.iter().map(|(k, x)| (k.clone(), swap(x, ids))).collect())
        }
        _ => v.clone(),
    }
}

#[tokio::test]
async fn sorted_phone_vectors() {
    let vec = vectors();
    let t = start().await;
    let sender = t.add_ws("Sender").await;
    let other = t.add_ws("Other").await;
    let phone = t.pair_phone(&[&sender, &other]).await;
    let phone2 = t.pair_phone(&[&sender]).await;
    let mut ids: HashMap<String, String> = HashMap::from([
        ("ws_pilatus001".into(), sender.id.clone()),
        ("ws_other00001".into(), other.id.clone()),
        ("ph_iphone0001".into(), phone.0.clone()),
        ("ph_iphone0002".into(), phone2.0.clone()),
    ]);
    // The stored texts: a phone's ids are the relay's, so each vector id is mapped to the id the relay gave.
    for m in vec["stored"].as_array().unwrap() {
        let (from, to) = (m["from"].as_str().unwrap(), m["to"].as_str().unwrap());
        let to_id = ids[to].clone();
        let id = if from.starts_with("ph_") {
            let p = if from == "ph_iphone0001" {
                &phone
            } else {
                &phone2
            };
            let (s, v) = t
                .phone(
                    p,
                    "POST",
                    "/v1/phone/send",
                    Some(json!({"to": to_id, "general": true, "text": "Hello"})),
                )
                .await;
            assert_eq!(s, 201, "fixture {}: {v}", m["id"]);
            v["id"].as_str().unwrap().to_string()
        } else {
            let msg = json!({"schema":"orch.msg/1", "id": m["id"], "from": sender.id, "to": to_id, "type": "text",
                "created_at": "2026-12-09T09:00:00Z", "body": {"text": "Hello"}});
            let (s, v) = t.call(&sender, "POST", "/v1/messages", Some(msg)).await;
            assert_eq!(s, 201, "fixture {}: {v}", m["id"]);
            m["id"].as_str().unwrap().to_string()
        };
        ids.insert(m["id"].as_str().unwrap().into(), id);
    }
    for c in vec["relay"].as_array().unwrap() {
        let name = c["name"].as_str().unwrap();
        let (s, v) = if let Some(m) = c.get("message") {
            t.call(&sender, "POST", "/v1/messages", Some(swap(m, &ids)))
                .await
        } else {
            let p = if c["phone"] == "ph_iphone0001" {
                &phone
            } else {
                &phone2
            };
            t.phone(p, "POST", "/v1/phone/send", Some(swap(&c["request"], &ids)))
                .await
        };
        assert_eq!(s as i64, c["expect"].as_i64().unwrap(), "{name}: {v}");
        if let Some(code) = c["error"].as_str() {
            assert_eq!(v["error"].as_str(), Some(code), "{name}: {v}");
        }
        if let Some(want) = c.get("stored_body") {
            let got = t
                .inbox(&sender)
                .await
                .into_iter()
                .find(|m| m["id"] == v["id"])
                .unwrap_or_else(|| panic!("{name}: the move is not in the workspace's inbox"));
            assert_eq!(got["from"], json!(phone.0), "{name}");
            assert_eq!(got["body"], swap(want, &ids), "{name}");
        }
    }
}
