//! ORCH-4504: every phone belongs to a person and reaches exactly what the person has a right on, while the
//! person's "Phones and browsers" switch is on (on by default).
mod common;
use common::*;
use serde_json::{json, Value};

async fn reach(t: &T, p: &(String, String)) -> Vec<String> {
    let (s, l) = t.phone(p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(s, 200, "{l}");
    let mut v: Vec<String> = l["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|w| w["id"].as_str().unwrap().to_string())
        .collect();
    v.sort();
    v
}

fn ids(ws: &[&Ws]) -> Vec<String> {
    let mut v: Vec<String> = ws.iter().map(|w| w.id.clone()).collect();
    v.sort();
    v
}

#[tokio::test]
async fn the_phone_follows_the_rights_of_its_person() {
    let t = start().await;
    let (a, b, c) = (
        t.add_ws("A").await,
        t.add_ws("B").await,
        t.add_ws("C").await,
    );
    let p = t.pair_phone(&[&a]).await;
    assert_eq!(reach(&t, &p).await, ids(&[&a]));
    let person = t.person_of(&p.0);
    t.set_rights(&person, &[&a.id, &b.id]).await;
    assert_eq!(
        reach(&t, &p).await,
        ids(&[&a, &b]),
        "a new right reaches the phone at once"
    );
    t.set_rights(&person, &[&c.id]).await;
    assert_eq!(
        reach(&t, &p).await,
        ids(&[&c]),
        "a right taken back is gone from the phone"
    );
    // the phone cannot send to a workspace it lost
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": a.id, "text": "hi"})),
        )
        .await;
    assert!(s >= 400, "{s} {v}");
    // the change is in the relay history
    let (_, h) = t.admin_json("GET", "/admin/api/history", None).await;
    assert!(
        h["items"]
            .as_array()
            .unwrap()
            .iter()
            .any(|x| x["kind"] == "phone_reach"),
        "{h}"
    );
}

#[tokio::test]
async fn the_switch_turns_every_phone_of_the_person_off_and_on() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let p = t.pair_phone(&[&a, &b]).await;
    let person = t.person_of(&p.0);
    let (s, v) = t
        .admin_json("GET", &format!("/admin/api/people/{person}"), None)
        .await;
    assert_eq!(s, 200);
    assert_eq!(v["devices"], true, "on by default: {v}");
    let (s, v) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/people/{person}"),
            Some(json!({"devices": false})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["devices"], false);
    assert!(
        reach(&t, &p).await.is_empty(),
        "off: the phone reaches nothing"
    );
    let (s, _) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/people/{person}"),
            Some(json!({"devices": "no"})),
        )
        .await;
    assert_eq!(s, 422);
    let (s, _) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/people/{person}"),
            Some(json!({"devices": true})),
        )
        .await;
    assert_eq!(s, 200);
    assert_eq!(reach(&t, &p).await, ids(&[&a, &b]));
}

#[tokio::test]
async fn phones_do_not_follow_the_web_app_switch() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    for on in [true, false] {
        let (s, v) = t
            .admin_json(
                "PUT",
                &format!("/admin/api/workspaces/{}/web-app", a.id),
                Some(json!({ "on": on })),
            )
            .await;
        assert_eq!(s, 200, "{v}");
        assert_eq!(reach(&t, &p).await, ids(&[&a]), "web app {on}");
    }
}

#[tokio::test]
async fn a_phone_with_a_person_has_no_list_and_no_other_person() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let p = t.pair_phone(&[&a]).await;
    let (s, v) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/phones/{}", p.0),
            Some(json!({"workspaces": [a.id, b.id]})),
        )
        .await;
    assert_eq!(s, 422, "{v}");
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/phones/{}/person", p.0),
            Some(json!({ "person": null })),
        )
        .await;
    assert_eq!(s, 422, "a phone always belongs to a person");
    let other = t.add_person_on(&[&b.id]).await;
    let (s, v) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/phones/{}/person", p.0),
            Some(json!({ "person": other })),
        )
        .await;
    assert_eq!(s, 422, "not moved to someone else: {v}");
    assert_eq!(reach(&t, &p).await, ids(&[&a]));
}

#[tokio::test]
async fn removing_the_person_removes_their_phones() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    let person = t.person_of(&p.0);
    let (s, _) = t
        .admin_json("DELETE", &format!("/admin/api/people/{person}"), None)
        .await;
    assert_eq!(s, 204);
    let (_, l) = t.admin_json("GET", "/admin/api/phones", None).await;
    assert!(
        l["items"]
            .as_array()
            .unwrap()
            .iter()
            .all(|x| x["id"] != p.0.as_str()),
        "{l}"
    );
    let (s, _) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(s, 401);
}

#[tokio::test]
async fn a_phone_without_a_person_is_removed_at_start() {
    // owner 18 Dec: no old path; such a phone is paired again with a code for its person
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    let keep = t.pair_phone(&[&a]).await;
    {
        let db = t.app.db.lock().unwrap();
        db.execute("UPDATE phones SET person_id=NULL WHERE id=?1", [&p.0])
            .unwrap();
        orch_relay::webapp::drop_phones_without_person(&db, &t.app.key).unwrap();
    }
    let (s, _) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(s, 401, "the phone without a person is gone");
    assert_eq!(
        reach(&t, &keep).await,
        ids(&[&a]),
        "a phone with a person stays"
    );
    let (_, h) = t.admin_json("GET", "/admin/api/history", None).await;
    assert!(
        h["items"]
            .as_array()
            .unwrap()
            .iter()
            .any(|x| x["kind"] == "phone_removed"),
        "{h}"
    );
    // and a phone has no list of its own to edit
    let (s, _) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/phones/{}", keep.0),
            Some(json!({"workspaces": [a.id]})),
        )
        .await;
    assert_eq!(s, 422);
}

#[tokio::test]
async fn a_drop_stays_when_the_rights_change() {
    // a workspace cuts a lost phone, and the phone itself leaves another: a later rights change does not undo it
    let t = start().await;
    let (a, b, c) = (
        t.add_ws("A").await,
        t.add_ws("B").await,
        t.add_ws("C").await,
    );
    let p = t.pair_phone(&[&a, &b]).await;
    let person = t.person_of(&p.0);
    let (s, _) = t
        .call(&a, "DELETE", &format!("/v1/phones/{}", p.0), None)
        .await;
    assert_eq!(s, 204);
    let (s, _) = t
        .phone(
            &p,
            "DELETE",
            &format!("/v1/phone/workspaces/{}", b.id),
            None,
        )
        .await;
    assert_eq!(s, 204);
    assert!(reach(&t, &p).await.is_empty());
    t.set_rights(&person, &[&a.id, &b.id, &c.id]).await;
    assert_eq!(
        reach(&t, &p).await,
        ids(&[&c]),
        "the drops stay, the new right comes"
    );
}

#[tokio::test]
async fn an_old_browser_link_of_the_person_follows_the_switch() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    let person = t.person_of(&p.0);
    t.as_old_browser(&p.0);
    {
        let db = t.app.db.lock().unwrap();
        orch_relay::webapp::sync(&db, &t.app.key).unwrap();
    }
    assert_eq!(reach(&t, &p).await, ids(&[&a]));
    let (s, _) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/people/{person}"),
            Some(json!({"devices": false})),
        )
        .await;
    assert_eq!(s, 200);
    assert!(
        reach(&t, &p).await.is_empty(),
        "the old link reaches nothing while the switch is off"
    );
}
