//! Find a ticket (ORCH-5923, contracts/relay-api.md "Find a ticket"): replays contracts/vectors/phone-find-v1.json
//! against the relay itself. A search goes only to a workspace that said it answers one, its answer reaches the
//! person's devices and nobody else, and an old answer leaves the feed.
mod common;
use common::*;
use serde_json::{json, Value};

const CID: &str = "5a0c7f52-3b1e-4c6d-9f20-7a1b2c3d4e00";

fn vectors() -> Value {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../contracts/vectors/phone-find-v1.json");
    serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}

async fn says(t: &T, w: &Ws, asks: Value) -> (u16, Value) {
    t.call(w, "PATCH", "/v1/me", Some(json!({"phone_asks": asks})))
        .await
}

async fn card(t: &T, p: &(String, String), w: &Ws) -> Value {
    let (s, v) = t.phone(p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(s, 200, "{v}");
    v["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["id"] == json!(w.id))
        .unwrap()
        .clone()
}

fn answer(w: &Ws, m: &Value) -> Value {
    let mut m = m.clone();
    m["id"] = mid().into();
    m["from"] = w.id.clone().into();
    m
}

/// The messages in a workspace's inbox that carry a search or its answer (the inbox also holds the relay's own
/// notes, like the changed workspace list after a pairing).
async fn finds_in_inbox(t: &T, w: &Ws) -> Vec<Value> {
    let mut got = t.inbox(w).await;
    got.retain(|m| m["body"].get("find").is_some() || m.to_string().contains("\"found\""));
    got
}

async fn found_in_feed(t: &T, p: &(String, String)) -> Vec<Value> {
    let (s, v) = t.phone(p, "GET", "/v1/feed", None).await;
    assert_eq!(s, 200, "{v}");
    let items = v["items"].as_array().unwrap();
    items
        .iter()
        .map(|i| {
            if i["message"].is_object() {
                i["message"].clone()
            } else {
                i.clone()
            }
        })
        .filter(|m| m["subtype"] == "found")
        .collect()
}

#[tokio::test]
async fn phone_find_vectors() {
    let vec = vectors();
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let (s, v) = says(&t, &w, json!(["find"])).await;
    assert_eq!(s, 200, "{v}");
    for c in vec["requests"].as_array().unwrap() {
        let name = c["name"].as_str().unwrap();
        let mut req = c["request"].clone();
        req["to"] = w.id.clone().into();
        let (s, v) = t.phone(&p, "POST", "/v1/phone/send", Some(req)).await;
        assert_eq!(s as i64, c["expect"].as_i64().unwrap(), "{name}: {v}");
        if let Some(want) = c.get("stored_body") {
            let got = t.inbox(&w).await;
            let got = got.iter().find(|m| m["id"] == v["id"]).expect(name);
            assert_eq!(got["from"], json!(p.0), "{name}");
            assert_eq!(&got["body"], want, "{name}");
        }
    }
    for c in vec["answers"].as_array().unwrap() {
        let name = c["name"].as_str().unwrap();
        let (s, v) = t
            .call(&w, "POST", "/v1/messages", Some(answer(&w, &c["message"])))
            .await;
        assert_eq!(s < 300, c["ok"] == true, "{name}: {s} {v}");
    }
    let got = found_in_feed(&t, &p).await;
    let ok = vec["answers"].as_array().unwrap().iter();
    assert_eq!(got.len(), ok.filter(|c| c["ok"] == true).count());
    assert_eq!(
        got[0]["state"]["found"],
        vec["answers"][0]["message"]["state"]["found"]
    );
}

#[tokio::test]
async fn an_older_orch_is_named_and_never_gets_the_search() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let find = json!({"to": w.id, "client_id": CID, "general": true, "find": {"words": "flower"}});
    // it never said that it answers a search
    assert_eq!(card(&t, &p, &w).await["ticket_search"], json!(false));
    let (_, me) = t.call(&w, "GET", "/v1/whoami", None).await;
    assert_eq!(me["phone_asks"], json!([]));
    let (s, v) = t
        .phone(&p, "POST", "/v1/phone/send", Some(find.clone()))
        .await;
    assert_eq!(s, 422, "{v}");
    assert_eq!(v["error"], "needs_update");
    assert_eq!(
        v["message"],
        "Pilatus needs an orch update before its tickets can be searched from the phone."
    );
    assert_eq!(finds_in_inbox(&t, &w).await, Vec::<Value>::new());
    // updated: it says so once; a word this relay does not know is left out
    let (s, v) = says(&t, &w, json!(["find", "later_thing"])).await;
    assert_eq!((s, &v["phone_asks"]), (200, &json!(["find"])));
    assert_eq!(card(&t, &p, &w).await["ticket_search"], json!(true));
    let (s, v) = t.phone(&p, "POST", "/v1/phone/send", Some(find)).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(finds_in_inbox(&t, &w).await.len(), 1);
    // and takes it back
    says(&t, &w, json!([])).await;
    assert_eq!(card(&t, &p, &w).await["ticket_search"], json!(false));
}

#[tokio::test]
async fn phone_asks_is_a_list_sent_on_its_own() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    for bad in [
        json!({"phone_asks": "find"}),
        json!({"phone_asks": [1]}),
        json!({"phone_asks": ["find"], "description": "x"}),
    ] {
        let (s, v) = t.call(&w, "PATCH", "/v1/me", Some(bad.clone())).await;
        assert_eq!(s, 422, "{bad}: {v}");
    }
}

#[tokio::test]
async fn a_workspace_never_sends_a_search() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    let msg = json!({"schema": "orch.msg/1", "id": mid(), "from": w.id, "to": p.0, "type": "text",
        "created_at": "2026-12-25T10:00:00Z",
        "body": {"client_id": CID, "general": true, "find": {"words": "a"}}});
    let (s, v) = t.call(&w, "POST", "/v1/messages", Some(msg)).await;
    assert_eq!(s, 422, "{v}");
}

#[tokio::test]
async fn an_answer_reaches_only_phones_with_that_workspace_and_leaves_the_feed_when_old() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let (mine, other) = (t.pair_phone(&[&a]).await, t.pair_phone(&[&b]).await);
    let first = vectors()["answers"][0]["message"].clone();
    let send = |m: Value| t.call(&a, "POST", "/v1/messages", Some(m));
    let (s, v) = send(answer(&a, &first)).await;
    assert!(s < 300, "{v}");
    assert_eq!(found_in_feed(&t, &mine).await.len(), 1);
    assert!(found_in_feed(&t, &other).await.is_empty());
    // another workspace's inbox never sees it
    assert_eq!(finds_in_inbox(&t, &b).await, Vec::<Value>::new());
    // eleven minutes later a new answer comes: the old one is gone from the feed
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE messages SET stored_at=stored_at-660 WHERE type='m2:state:found'",
            [],
        )
        .unwrap();
    let newer = answer(&a, &first);
    let (s, v) = send(newer.clone()).await;
    assert!(s < 300, "{v}");
    let got = found_in_feed(&t, &mine).await;
    assert_eq!(got.len(), 1);
    assert_eq!(got[0]["id"], newer["id"]);
}
