//! Start tab (ORCH-3542, relay-api.md `PUT /v1/me/pins`): a workspace's pins and its dashboard address reach only
//! the phones that have it on their list; bad input stores nothing.
mod common;
use common::*;
use serde_json::{json, Value};

fn pins() -> Value {
    json!([
        {"kind": "app", "title": "Board", "url": "https://pub.example/a/board/"},
        {"kind": "file", "title": "Q3 report.pdf", "url": "https://pub.example/f/f_q3rep01#k=Kk0123"}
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
async fn pins_and_dashboard_reach_only_its_phones() {
    let t = start().await;
    let a = t.add_ws("Reports").await;
    let b = t.add_ws("Bank").await;
    let p = t.pair_phone(&[&a, &b]).await;
    let other = t.pair_phone(&[&b]).await;

    // nothing sent yet: an empty list and no address
    let (_, w) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(item(&w, &a.id).unwrap()["pins"], json!([]));
    assert_eq!(item(&w, &a.id).unwrap()["dashboard_url"], Value::Null);

    let (s, v) = t
        .call(&a, "PUT", "/v1/me/pins", Some(json!({"items": pins()})))
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["items"], pins());
    assert!(v["updated_at"].is_string());
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/dashboard", a.id),
            Some(json!({"url": "https://reports.example"})),
        )
        .await;
    assert_eq!(s, 200);

    let (_, w) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    let ia = item(&w, &a.id).unwrap();
    assert_eq!(ia["pins"], pins());
    assert_eq!(ia["dashboard_url"], "https://reports.example");
    assert_eq!(item(&w, &b.id).unwrap()["pins"], json!([]));

    // sealed at rest (crypto.md section 2): the key of a file link is not readable in the database
    let raw: Vec<u8> = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT pins FROM workspaces WHERE id=?1", [&a.id], |r| {
            r.get(0)
        })
        .unwrap();
    assert!(!String::from_utf8_lossy(&raw).contains("Kk0123"));
    assert!(!String::from_utf8_lossy(&raw).contains("pub.example"));

    // a phone without this workspace never sees its pins
    let (_, w) = t.phone(&other, "GET", "/v1/phone/workspaces", None).await;
    assert!(item(&w, &a.id).is_none());
    assert!(!w.to_string().contains("f_q3rep01"));

    // [] clears the list
    let (s, _) = t
        .call(&a, "PUT", "/v1/me/pins", Some(json!({"items": []})))
        .await;
    assert_eq!(s, 200);
    let (_, w) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(item(&w, &a.id).unwrap()["pins"], json!([]));
}

#[tokio::test]
async fn bad_pins_store_nothing() {
    let t = start().await;
    let a = t.add_ws("Reports").await;
    let p = t.pair_phone(&[&a]).await;
    t.call(&a, "PUT", "/v1/me/pins", Some(json!({"items": pins()})))
        .await;
    let many: Vec<Value> = (0..51)
        .map(
            |i| json!({"kind": "app", "title": format!("A{i}"), "url": "https://pub.example/a/x/"}),
        )
        .collect();
    for body in [
        json!({"items": many}),
        json!({"items": [{"kind": "app", "title": "x", "url": "http://pub.example/a/x/"}]}),
        json!({"items": [{"kind": "app", "title": "x", "url": "javascript:alert(1)"}]}),
        json!({"items": [pins()[0].clone(), {"kind": "file", "title": "", "url": "https://pub.example/f/x"}]}),
        json!({"items": pins(), "other": 1}),
        json!({"pins": pins()}),
    ] {
        let (s, v) = t.call(&a, "PUT", "/v1/me/pins", Some(body.clone())).await;
        assert_eq!(s, 422, "{body} {v}");
    }
    let (_, w) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(
        item(&w, &a.id).unwrap()["pins"],
        pins(),
        "the old list stays"
    );
    // no token, no pins
    let none = Ws {
        id: a.id.clone(),
        token: "orn_wrong".into(),
    };
    let (s, _) = t
        .call(&none, "PUT", "/v1/me/pins", Some(json!({"items": []})))
        .await;
    assert_eq!(s, 401);
}
