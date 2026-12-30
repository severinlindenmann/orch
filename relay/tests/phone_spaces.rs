//! Spaces on the phone (ORCH-4228, relay-api.md `PUT /v1/me/spaces`): a workspace's Space list reaches only the
//! phones that have it on their list, is sealed at rest, and never takes a field that is not on the list.
mod common;
use common::*;
use serde_json::{json, Value};

fn spaces() -> Value {
    json!([
        {"id": "s_trip2027", "name": "World Trip 2027", "icon": "🌍", "goal": "Ten weeks, three continents",
         "ends": "2027-09-30", "open": 4, "done": 2, "working": 1, "chat": "t_lead01"},
        {"id": "s_camp2027", "name": "Summer camp 2027", "open": 0, "done": 0, "working": 0}
    ])
}

fn item<'a>(list: &'a Value, id: &str) -> Option<&'a Value> {
    list["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|i| i["id"] == id)
}

#[tokio::test]
async fn spaces_reach_only_the_phones_of_their_workspace() {
    let t = start().await;
    let a = t.add_ws("Travel").await;
    let b = t.add_ws("Bank").await;
    let p = t.pair_phone(&[&a, &b]).await;
    let other = t.pair_phone(&[&b]).await;

    let (_, w) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(item(&w, &a.id).unwrap()["spaces"], json!([]));

    let (s, v) = t
        .call(&a, "PUT", "/v1/me/spaces", Some(json!({"items": spaces()})))
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["items"], spaces());

    let (_, w) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(item(&w, &a.id).unwrap()["spaces"], spaces());
    assert_eq!(item(&w, &b.id).unwrap()["spaces"], json!([]));

    // a phone without this workspace sees nothing of it
    let (_, w) = t.phone(&other, "GET", "/v1/phone/workspaces", None).await;
    assert!(!w.to_string().contains("World Trip"));

    // sealed at rest
    let raw: Vec<u8> = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT spaces FROM workspaces WHERE id=?1", [&a.id], |r| {
            r.get(0)
        })
        .unwrap();
    assert!(!String::from_utf8_lossy(&raw).contains("World Trip"));

    // a phone that drops the workspace loses its Spaces with it
    let (s, _) = t
        .phone(
            &p,
            "DELETE",
            &format!("/v1/phone/workspaces/{}", a.id),
            None,
        )
        .await;
    assert_eq!(s, 204);
    let (_, w) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert!(!w.to_string().contains("World Trip"));
}

#[tokio::test]
async fn a_bad_list_stores_nothing() {
    let t = start().await;
    let a = t.add_ws("Travel").await;
    let p = t.pair_phone(&[&a]).await;
    t.call(&a, "PUT", "/v1/me/spaces", Some(json!({"items": spaces()})))
        .await;
    let many: Vec<Value> = (0..31)
        .map(|i| json!({"id": format!("s_space{i:02}"), "name": "x", "open": 0, "done": 0, "working": 0}))
        .collect();
    let mut notes = spaces();
    notes[0]["notes"] = json!("private");
    let mut files = spaces();
    files[0]["files"] = json!(["passport.pdf"]);
    for body in [
        json!({"items": many}),
        json!({"items": notes}),
        json!({"items": files}),
        json!({"items": [spaces()[0], spaces()[0]]}),
        json!({"items": spaces(), "other": 1}),
        json!({"spaces": spaces()}),
    ] {
        let (s, v) = t.call(&a, "PUT", "/v1/me/spaces", Some(body.clone())).await;
        assert_eq!(s, 422, "{body} {v}");
    }
    let (_, w) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(
        item(&w, &a.id).unwrap()["spaces"],
        spaces(),
        "the old list stays"
    );

    // a phone can not write it, and a wrong token neither
    let (s, _) = t
        .phone(&p, "PUT", "/v1/me/spaces", Some(json!({"items": []})))
        .await;
    assert_eq!(s, 401);
    let none = Ws {
        id: a.id.clone(),
        token: "orn_wrong".into(),
    };
    let (s, _) = t
        .call(&none, "PUT", "/v1/me/spaces", Some(json!({"items": []})))
        .await;
    assert_eq!(s, 401);
}
