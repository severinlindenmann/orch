//! The Inbox on the phone (ORCH-4005, contracts/relay-api.md "The Inbox on the phone"): replays every `relay` entry of
//! contracts/vectors/inbox-phone-v1.json against the relay itself, in order, and checks that only the phone a view
//! went to may read its thumbs.
mod common;
use common::*;
use serde_json::{json, Value};
use std::collections::HashMap;

fn vectors() -> Value {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../contracts/vectors/inbox-phone-v1.json");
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

async fn upload(t: &T, w: &Ws, data: Vec<u8>) -> String {
    let r = t
        .http
        .post(format!("{}/v1/blobs", t.base))
        .header("X-Orch-Workspace", &w.id)
        .header("Authorization", format!("Bearer {}", w.token))
        .body(data)
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 201);
    r.json::<Value>().await.unwrap()["blob_id"]
        .as_str()
        .unwrap()
        .to_string()
}

async fn phone_blob(t: &T, p: &(String, String), id: &str) -> u16 {
    t.http
        .get(format!("{}/v1/phone/blobs/{id}", t.base))
        .header("X-Orch-Phone", &p.0)
        .header("Authorization", format!("Bearer {}", p.1))
        .send()
        .await
        .unwrap()
        .status()
        .as_u16()
}

#[tokio::test]
async fn inbox_phone_vectors() {
    let vec = vectors();
    let t = start().await;
    let sender = t.add_ws("Sender").await;
    let phone = t.pair_phone(&[&sender]).await;
    let ids: HashMap<String, String> = HashMap::from([
        ("ws_pilatus001".into(), sender.id.clone()),
        ("ph_iphone0001".into(), phone.0.clone()),
    ]);
    for c in vec["relay"].as_array().unwrap() {
        let name = c["name"].as_str().unwrap();
        // the thumbs this case's workspace uploaded first; a case without any keeps the vector's (unknown) ids
        let mut local = ids.clone();
        if let Some(thumbs) = c["thumbs"].as_array() {
            for th in thumbs {
                let (vid, size) = (th[0].as_str().unwrap(), th[1].as_u64().unwrap());
                let real = upload(&t, &sender, vec![7u8; size as usize]).await;
                local.insert(vid.to_string(), real);
            }
        }
        let (s, v) = if let Some(m) = c.get("message") {
            t.call(&sender, "POST", "/v1/messages", Some(swap(m, &local)))
                .await
        } else {
            t.phone(
                &phone,
                "POST",
                "/v1/phone/send",
                Some(swap(&c["request"], &local)),
            )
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
                .unwrap_or_else(|| panic!("{name}: the action is not in the workspace's inbox"));
            assert_eq!(got["from"], json!(phone.0), "{name}");
            assert_eq!(got["body"], swap(want, &local), "{name}");
        }
    }
}

fn view(thumb: &str, size: usize) -> Value {
    json!({"rev": 1, "at": "2026-12-17T14:02:00Z", "waiting": 1, "groups": [{"batch": "b_1a2b3c4d5e6f7a8b",
        "came_at": "2026-12-17T13:41:00Z", "source": "phone", "items": [{"id": "m_ib00000000000001",
        "kind": "picture", "where": "waiting", "thumb": {"blob_id": thumb, "size": size}}]}]})
}

#[tokio::test]
async fn only_the_phone_a_view_went_to_reads_its_thumbs() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let mine = t.pair_phone(&[&a]).await;
    let other = t.pair_phone(&[&a]).await;
    let shown = upload(&t, &a, b"thumb bytes".to_vec()).await;
    let unnamed = upload(&t, &a, b"never named".to_vec()).await;
    let m = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": mine.0, "type": "text",
        "created_at": "2026-12-17T14:02:00Z",
        "body": {"text": "Inbox: 1 waiting", "general": true, "update": {"kind": "note"},
            "inbox_view": view(&shown, 11)}});
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(phone_blob(&t, &mine, &shown).await, 200);
    assert_eq!(
        phone_blob(&t, &mine, &unnamed).await,
        404,
        "never named in a view"
    );
    assert_eq!(
        phone_blob(&t, &other, &shown).await,
        404,
        "the view went to another phone"
    );
    // a size that does not match the upload is refused
    let m = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": mine.0, "type": "text",
        "created_at": "2026-12-17T14:02:00Z",
        "body": {"text": "Inbox: 1 waiting", "general": true, "update": {"kind": "note"},
            "inbox_view": view(&shown, 12)}});
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 422, "{v}");
}
