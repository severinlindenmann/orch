//! Private-reach apps on their own host name on the private-network listener (ORCH-4443): the operator's
//! ORCH_PUBLISH_APP_HOSTS entry, the app's reach picks the listener, the link check is the same.
mod common;
use common::*;
use orch_publish::config::AppHost;
use orch_publish::{admin_router, new_state, private_router, public_router};

const HOST: &str = "travel.private.test";
const PRIV_HOST: &str = "publish.internal";

/// A server with a private address where `HOST` belongs to app `app` of a new workspace "A".
async fn with_private_host(app: &str) -> (T, (String, String)) {
    let t0 = setup_private();
    let ws = t0.workspace("A", all_rights()).await;
    let mut cfg = t0.st.cfg.clone();
    cfg.app_hosts = vec![AppHost {
        host: HOST.into(),
        app: app.into(),
        workspace: ws.0.clone(),
    }];
    cfg.validate().unwrap();
    let st = new_state(cfg).unwrap();
    let t = T {
        public: public_router(st.clone()),
        admin: admin_router(st.clone()),
        private: private_router(st.clone()),
        st,
        dir: t0.dir,
    };
    (t, ws)
}

async fn deploy(t: &T, ws: &(String, String), toml: &str, q: &str) -> Resp {
    let app = format!("name = \"trip\"\nstack = \"static\"\nabout = \"x\"\n{toml}\n");
    t.api(
        ws,
        "PUT",
        &format!("/v1/apps/trip{q}"),
        bundle(&[
            ("app.toml", app.as_str()),
            ("index.html", "<h1>budget</h1>"),
            ("sw.js", "self.addEventListener('fetch', () => {});"),
        ]),
    )
    .await
}

async fn private_host(t: &T, uri: &str, headers: &[(&str, &str)]) -> Resp {
    let mut h = vec![("host", HOST)];
    h.extend_from_slice(headers);
    call(&t.private, "GET", uri, &h, vec![]).await
}

#[tokio::test]
async fn open_private_app_answers_on_its_host_on_the_private_listener_only() {
    let (t, ws) = with_private_host("trip").await;
    let r = deploy(&t, &ws, "reach = \"private\"\nauth = false", "").await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["url"], format!("https://{HOST}"));
    assert_eq!(r.json()["stable_url"], format!("https://{HOST}/"));
    // its own origin on the private listener: whole path, no sandbox, its service worker at the root
    let p = private_host(&t, "/", &[]).await;
    assert_eq!(p.status, 200, "{}", p.text());
    assert!(p.text().contains("<h1>budget</h1>"));
    assert!(p.headers.get("content-security-policy").is_none());
    let sw = private_host(&t, "/sw.js", &[]).await;
    assert_eq!(sw.status, 200);
    // port and a trailing dot do not matter
    let p = call(
        &t.private,
        "GET",
        "/",
        &[("host", "Travel.Private.test.:443")],
        vec![],
    )
    .await;
    assert_eq!(p.status, 200);
    // the same name on the public listener answers nothing
    let p = call(&t.public, "GET", "/", &[("host", HOST)], vec![]).await;
    assert_eq!(p.status, 404);
    assert!(!p.text().contains("budget"));
    // a write from a page elsewhere is refused; from the app itself or a script without Origin it passes
    let w = |o: &'static str| {
        let mut h = vec![("host", HOST)];
        if !o.is_empty() {
            h.push(("origin", o));
        }
        let r = t.private.clone();
        async move { call(&r, "POST", "/x", &h, vec![]).await.status }
    };
    assert_eq!(w("https://evil.example").await, 401);
    assert_ne!(w("https://travel.private.test").await, 401);
    assert_ne!(w("").await, 401);
    // nothing of publish itself on the host name
    assert_eq!(private_host(&t, "/_/style.css", &[]).await.status, 404);
}

#[tokio::test]
async fn private_app_with_a_link_keeps_the_same_link_check_on_its_host() {
    let (t, ws) = with_private_host("trip").await;
    let r = deploy(&t, &ws, "reach = \"private\"", "?days=7").await;
    assert_eq!(r.status, 200, "{}", r.text());
    let tok = r.json()["view_token"].as_str().unwrap().to_string();
    assert_eq!(private_host(&t, "/", &[]).await.status, 401);
    assert_eq!(private_host(&t, "/?token=apv_nope", &[]).await.status, 401);
    let r = private_host(&t, &format!("/?token={tok}"), &[]).await;
    assert_eq!(r.status, 302);
    assert_eq!(r.headers["location"], format!("https://{HOST}/"));
    let set = r.headers["set-cookie"].to_str().unwrap().to_string();
    assert!(set.starts_with("orch_app=") && set.contains("HttpOnly") && set.contains("Secure"));
    let cookie = set.split(';').next().unwrap().to_string();
    let p = private_host(&t, "/", &[("cookie", &cookie)]).await;
    assert_eq!(p.status, 200, "{}", p.text());
    assert!(p.text().contains("budget"));
    // a write from another origin with the cookie is refused
    let w = call(
        &t.private,
        "POST",
        "/x",
        &[
            ("host", HOST),
            ("cookie", &cookie),
            ("origin", "https://evil.private.test"),
        ],
        vec![],
    )
    .await;
    assert_eq!(w.status, 401);
    // the public listener does not serve it, cookie or not
    let p = call(
        &t.public,
        "GET",
        "/",
        &[("host", HOST), ("cookie", &cookie)],
        vec![],
    )
    .await;
    assert_eq!(p.status, 404);
}

#[tokio::test]
async fn public_reach_app_is_not_served_on_the_private_listener() {
    let (t, ws) = with_private_host("trip").await;
    let r = deploy(&t, &ws, "reach = \"public\"\nauth = false", "").await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(private_host(&t, "/", &[]).await.status, 404);
    let p = call(&t.public, "GET", "/", &[("host", HOST)], vec![]).await;
    assert_eq!(p.status, 200);
}

#[tokio::test]
async fn host_answers_nothing_when_another_workspace_owns_the_app() {
    let (t, _ws) = with_private_host("trip").await;
    let other = t.workspace("B", all_rights()).await;
    let r = deploy(&t, &other, "reach = \"private\"\nauth = false", "").await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["url"], format!("http://{PRIV_HOST}/a/trip"));
    assert_eq!(private_host(&t, "/", &[]).await.status, 404);
}

#[tokio::test]
async fn old_private_address_moves_to_the_host_name() {
    let (t, ws) = with_private_host("trip").await;
    let r = deploy(&t, &ws, "reach = \"private\"\nauth = false", "").await;
    assert_eq!(r.status, 200, "{}", r.text());
    let r = call(
        &t.private,
        "GET",
        "/a/trip/x?y=1",
        &[("host", PRIV_HOST)],
        vec![],
    )
    .await;
    assert_eq!(r.status, 307);
    assert_eq!(r.headers["location"], format!("https://{HOST}/x?y=1"));
    // a path that looks like another host stays a path on the app's own host
    let r = call(
        &t.private,
        "GET",
        "/a/trip//evil.test/x",
        &[("host", PRIV_HOST)],
        vec![],
    )
    .await;
    assert_eq!(r.status, 307);
    assert!(r.headers["location"]
        .to_str()
        .unwrap()
        .starts_with(&format!("https://{HOST}/")));
    // a name the operator did not give stays closed on the private listener
    let r = call(
        &t.private,
        "GET",
        "/",
        &[("host", "other.private.test")],
        vec![],
    )
    .await;
    assert_eq!(r.status, 404);
    // an old secret address of the open app moves to the plain path
    let r = call(
        &t.private,
        "GET",
        "/a/trip/~abc/x",
        &[("host", PRIV_HOST)],
        vec![],
    )
    .await;
    assert_eq!(r.status, 307);
    assert_eq!(r.headers["location"], format!("https://{HOST}/x"));
}

#[test]
fn an_app_host_on_the_private_address_stops_the_start() {
    let mut c = orch_publish::Config::new(std::env::temp_dir(), "t".into());
    c.private_listen = Some("127.0.0.1:0".into());
    c.private_url = Some(format!("http://{PRIV_HOST}"));
    c.app_hosts = vec![AppHost {
        host: PRIV_HOST.into(),
        app: "trip".into(),
        workspace: "ws_1".into(),
    }];
    assert!(c.validate().is_err());
}
