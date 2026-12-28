//! PATCH /v1/apps/<name>: an app's settings without a new upload (ORCH-2465).
mod common;
use common::*;

async fn put(t: &T, ws: &(String, String), name: &str, extra: &str) -> Resp {
    let toml = format!("name = \"{name}\"\nstack = \"static\"\n{extra}\n");
    t.api(
        ws,
        "PUT",
        &format!("/v1/apps/{name}?days=7"),
        bundle(&[("app.toml", &toml), ("index.html", "<h1>hi</h1>")]),
    )
    .await
}

async fn set(t: &T, ws: &(String, String), name: &str, q: &str) -> Resp {
    t.api(ws, "PATCH", &format!("/v1/apps/{name}?{q}"), vec![])
        .await
}

async fn get(r: &axum::Router, uri: &str) -> u16 {
    call(r, "GET", uri, &[("host", "publish.internal")], vec![])
        .await
        .status
        .as_u16()
}

#[tokio::test]
async fn link_on_off_and_a_new_link() {
    let t = setup_private();
    let ws = t.workspace("A", all_rights()).await;
    let first = put(&t, &ws, "app", "").await.json();
    let tok1 = first["view_token"].as_str().unwrap().to_string();
    // nothing asked: nothing changes, no new link
    let same = set(&t, &ws, "app", "").await;
    assert_eq!(same.status, 200, "{}", same.text());
    assert!(same.json()["view_token"].is_null());
    assert_eq!(same.json()["auth"], true);
    // a new link: the old one stops working
    let j = set(&t, &ws, "app", "new_token=1").await.json();
    let tok2 = j["view_token"].as_str().unwrap().to_string();
    assert_ne!(tok1, tok2);
    assert_eq!(get(&t.public, &format!("/a/app/?token={tok1}")).await, 401);
    assert_eq!(get(&t.public, &format!("/a/app/?token={tok2}")).await, 302);
    // open without a link
    let j = set(&t, &ws, "app", "auth=0").await.json();
    assert_eq!(j["auth"], false);
    assert!(j["view_token"].is_null());
    assert_eq!(get(&t.public, "/a/app/").await, 200);
    assert_eq!(set(&t, &ws, "app", "new_token=1").await.status, 422);
    // the link back on: a fresh one, never the old
    let j = set(&t, &ws, "app", "auth=1").await.json();
    let tok3 = j["view_token"].as_str().unwrap();
    assert_ne!(tok3, tok2);
    assert_eq!(get(&t.public, "/a/app/").await, 401);
    assert_eq!(get(&t.public, &format!("/a/app/?token={tok2}")).await, 401);
    assert_eq!(get(&t.public, &format!("/a/app/?token={tok3}")).await, 302);
}

#[tokio::test]
async fn moving_to_the_private_network_and_back() {
    let t = setup_private();
    let ws = t.workspace("A", all_rights()).await;
    let tok1 = put(&t, &ws, "mv", "").await.json()["view_token"]
        .as_str()
        .unwrap()
        .to_string();
    let j = set(&t, &ws, "mv", "reach=private").await.json();
    assert_eq!(j["reach"], "private");
    assert_eq!(j["url"], "http://publish.internal/a/mv");
    let tok2 = j["view_token"].as_str().unwrap().to_string();
    assert_ne!(tok1, tok2);
    assert_eq!(get(&t.public, &format!("/a/mv/?token={tok2}")).await, 404);
    assert_eq!(get(&t.private, &format!("/a/mv/?token={tok2}")).await, 302);
    let j = set(&t, &ws, "mv", "reach=public").await.json();
    assert_eq!(j["url"], "https://publish.test/a/mv");
    assert_eq!(get(&t.private, "/a/mv/").await, 404);
    assert_eq!(set(&t, &ws, "mv", "reach=moon").await.status, 422);
    assert_eq!(set(&t, &ws, "mv", "auth=maybe").await.status, 422);
}

#[tokio::test]
async fn days_and_permanent() {
    let t = setup_private();
    let ws = t.workspace("A", all_rights()).await;
    put(&t, &ws, "keep", "").await;
    let j = set(&t, &ws, "keep", "permanent=1").await.json();
    assert!(j["expires_at"].is_null());
    let j = set(&t, &ws, "keep", "days=3").await.json();
    assert!(j["expires_at"].is_string());
    // leaving the end out keeps it
    let again = set(&t, &ws, "keep", "auth=1").await.json();
    assert_eq!(again["expires_at"], j["expires_at"]);
    assert_eq!(set(&t, &ws, "keep", "days=0").await.status, 422);
}

#[tokio::test]
async fn the_same_rights_as_a_deploy_and_only_your_own_app() {
    let t = setup_private();
    let ws = t.workspace("A", basic_rights()).await;
    let other = t.workspace("B", all_rights()).await;
    assert_eq!(put(&t, &ws, "mine", "").await.status, 200);
    // open on the internet needs the public right; permanent needs its right too
    let no = set(&t, &ws, "mine", "auth=0").await;
    assert_eq!(no.status, 403);
    // the word the app pages use, and who can change it (full test, 28 Dec)
    assert!(no
        .text()
        .contains("may not share apps without an access link. The publish admin can allow it."));
    assert_eq!(set(&t, &ws, "mine", "permanent=1").await.status, 403);
    // open on the private network is fine without it
    assert_eq!(
        set(&t, &ws, "mine", "reach=private&auth=0").await.status,
        200
    );
    // another workspace's app does not exist for you
    assert_eq!(set(&t, &other, "mine", "auth=1").await.status, 404);
    assert_eq!(set(&t, &ws, "nothere", "auth=1").await.status, 404);
}

#[tokio::test]
async fn no_private_address_no_private_reach() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    put(&t, &ws, "app", "").await;
    assert_eq!(set(&t, &ws, "app", "reach=private").await.status, 422);
}

#[tokio::test]
async fn an_open_private_app_gets_a_new_secret_address_after_a_change() {
    let t = setup_private();
    let ws = t.workspace("A", all_rights()).await;
    put(&t, &ws, "po", "reach = \"private\"\nauth = false").await;
    let first = call(
        &t.private,
        "GET",
        "/a/po/",
        &[("host", "publish.internal")],
        vec![],
    )
    .await;
    assert_eq!(first.status.as_u16(), 302);
    let old = first.headers["location"].to_str().unwrap().to_string();
    assert!(old.contains("/~"), "{old}");
    assert_eq!(get(&t.private, &old).await, 200);
    // the link on and off again: back to the same settings, but never the same secret address
    set(&t, &ws, "po", "auth=1").await;
    set(&t, &ws, "po", "auth=0").await;
    assert_eq!(get(&t.private, &old).await, 404);
    let now = call(
        &t.private,
        "GET",
        "/a/po/",
        &[("host", "publish.internal")],
        vec![],
    )
    .await;
    let new = now.headers["location"].to_str().unwrap().to_string();
    assert_ne!(new, old);
    assert_eq!(get(&t.private, &new).await, 200);
}
