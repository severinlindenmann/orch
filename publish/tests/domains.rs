//! An app's own domain, set by its workspace (ORCH-3268): who may set it, the proof that the workspace
//! controls the name, the DNS check, the proxy's question before https, and routing by Host.
mod common;
use axum::body::Body;
use axum::extract::ConnectInfo;
use axum::http::Request;
use common::*;
use orch_publish::config::{parse_domain_ips, parse_domain_reserved, AppHost};
use serde_json::json;
use std::net::{IpAddr, SocketAddr};
use tower::ServiceExt;

const OPEN_TOML: &str = "name = \"site\"\nstack = \"static\"\nabout = \"x\"\npublic = true\n";
const LINK_TOML: &str = "name = \"site\"\nstack = \"static\"\nabout = \"x\"\n";
const V4: &str = "203.0.113.10";
const V6: &str = "2001:db8::10";
const HOST: &str = "travel.example.test";

fn ip(s: &str) -> IpAddr {
    s.parse().unwrap()
}

/// A server with own domains on (its addresses are V4 and V6) and an empty DNS table.
fn on() -> T {
    let t = setup_with(|c| c.domain_ips = vec![ip(V4), ip(V6)]);
    *t.st.dns_fixed.lock().unwrap() = Some(Default::default());
    t
}

fn dns(t: &T, host: &str, ips: &[&str]) {
    t.st.dns_fixed
        .lock()
        .unwrap()
        .as_mut()
        .unwrap()
        .addrs
        .insert(host.into(), ips.iter().map(|i| ip(i)).collect());
}

/// Puts the workspace's proof for `host` into DNS, as the person who controls the name would.
fn prove(t: &T, ws: &(String, String), host: &str) {
    let value = orch_publish::domains::proof_value(&t.st, host, &ws.0);
    t.st.dns_fixed
        .lock()
        .unwrap()
        .as_mut()
        .unwrap()
        .txt
        .insert(orch_publish::domains::proof_name(host), vec![value]);
}

async fn deploy(t: &T, ws: &(String, String), name: &str, toml: &str, q: &str) -> Resp {
    let toml = toml.replace("\"site\"", &format!("\"{name}\""));
    let body = bundle(&[
        ("app.toml", &toml),
        ("index.html", &format!("<h1>{name}</h1>")),
    ]);
    let r = t.api(ws, "PUT", &format!("/v1/apps/{name}{q}"), body).await;
    assert_eq!(r.status, 200, "{}", r.text());
    r
}

async fn set(t: &T, ws: &(String, String), app: &str, domain: &str) -> Resp {
    t.api(
        ws,
        "PUT",
        &format!("/v1/apps/{app}/domain"),
        json!({"domain": domain}).to_string().into_bytes(),
    )
    .await
}

async fn on_host(t: &T, host: &str, uri: &str) -> Resp {
    call(&t.public, "GET", uri, &[("host", host)], vec![]).await
}

/// The proxy's question, as it arrives: from `peer`, with these headers.
async fn ask_as(t: &T, domain: &str, peer: Option<&str>, headers: &[(&str, &str)]) -> u16 {
    let enc: String = domain
        .bytes()
        .map(|b| match b {
            b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9' | b'.' | b'-' => (b as char).to_string(),
            _ => format!("%{b:02X}"),
        })
        .collect();
    let mut b = Request::builder()
        .method("GET")
        .uri(format!("/_/ask-domain?domain={enc}"));
    for (k, v) in headers {
        b = b.header(*k, *v);
    }
    let mut req = b.body(Body::empty()).unwrap();
    if let Some(p) = peer {
        req.extensions_mut()
            .insert(ConnectInfo(p.parse::<SocketAddr>().unwrap()));
    }
    t.public
        .clone()
        .oneshot(req)
        .await
        .unwrap()
        .status()
        .as_u16()
}

/// The question as the proxy on the same machine asks it.
async fn ask(t: &T, domain: &str) -> u16 {
    ask_as(
        t,
        domain,
        Some("127.0.0.1:50000"),
        &[("host", "127.0.0.1:8102")],
    )
    .await
}

/// Makes the last DNS check of `host` old, so the next question looks the name up again.
fn age_check(t: &T, host: &str) {
    t.st.db
        .lock()
        .unwrap()
        .execute(
            "UPDATE app_domains SET checked_at='2020-01-01T00:00:00Z' WHERE host=?1",
            [host],
        )
        .unwrap();
}

/// Makes the last proof lookup of `host` old, so the next check looks the proof up again.
fn age_proof(t: &T, host: &str) {
    t.st.db
        .lock()
        .unwrap()
        .execute(
            "UPDATE app_domains SET proof_checked_at='2020-01-01T00:00:00Z' WHERE host=?1",
            [host],
        )
        .unwrap();
}

/// The domain of the workspace's only app, as its app list shows it.
async fn domain_of(t: &T, ws: &(String, String)) -> serde_json::Value {
    t.api(ws, "GET", "/v1/apps", vec![]).await.json()["items"][0]["domain"].clone()
}

/// Takes every proof entry for `host` out of DNS (the domain lapsed, or its new holder never made one).
fn unprove(t: &T, host: &str) {
    t.st.dns_fixed
        .lock()
        .unwrap()
        .as_mut()
        .unwrap()
        .txt
        .remove(&orch_publish::domains::proof_name(host));
}

/// Workspace A with the open static app `site` on HOST, DNS pointing here, checked good.
async fn ready() -> (T, (String, String)) {
    let t = on();
    let a = t.workspace("A", all_rights()).await;
    deploy(&t, &a, "site", OPEN_TOML, "").await;
    dns(&t, HOST, &[V4]);
    prove(&t, &a, HOST);
    let r = set(&t, &a, "site", HOST).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["domain"]["status"], "ready", "{}", r.text());
    (t, a)
}

#[test]
fn settings_are_parsed_and_bad_ones_refused() {
    assert_eq!(
        parse_domain_ips("203.0.113.10, 2001:DB8::10 203.0.113.10").unwrap(),
        vec![ip(V4), ip(V6)]
    );
    assert!(parse_domain_ips("").unwrap().is_empty());
    for bad in [
        "publish.example.com",
        "0.0.0.0",
        "127.0.0.1",
        "::",
        "::1",
        "203.0.113",
    ] {
        assert!(parse_domain_ips(bad).is_err(), "{bad} was accepted");
    }
    assert_eq!(
        parse_domain_reserved("Relay.Example.com .example.org").unwrap(),
        vec!["relay.example.com", ".example.org"]
    );
    assert!(parse_domain_reserved("not_a_name").is_err());
    // a refused setting stops the start (fail closed)
    let mut c = orch_publish::Config::new(std::env::temp_dir(), "t".into());
    c.domain_error = Some("ORCH_PUBLISH_DOMAIN_IPS entry 'x' is not an IP address".into());
    assert!(c.validate().is_err());
}

#[tokio::test]
async fn off_by_default_nothing_is_stored_asked_or_routed() {
    let t = setup();
    *t.st.dns_fixed.lock().unwrap() = Some(Default::default());
    let a = t.workspace("A", all_rights()).await;
    let d = deploy(&t, &a, "site", OPEN_TOML, "").await;
    assert!(d.json()["domain"].is_null());
    dns(&t, HOST, &[V4]);
    let r = set(&t, &a, "site", HOST).await;
    assert_eq!(r.status, 403, "{}", r.text());
    assert!(r.text().contains("turned off"), "{}", r.text());
    assert_eq!(
        t.api(&a, "POST", "/v1/apps/site/domain/check", vec![])
            .await
            .status,
        403
    );
    assert_eq!(ask(&t, HOST).await, 404);
    let who = t.api(&a, "GET", "/v1/whoami", vec![]).await.json();
    assert!(who["own_domains"].is_null(), "{who}");
    // a row left from a time it was on is neither served nor allowed https
    orch_publish::db::put_domain(
        &t.st.db.lock().unwrap(),
        HOST,
        "site",
        &a.0,
        "2026-01-01T00:00:00Z",
    )
    .unwrap();
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE app_domains SET verified_at=added_at", [])
        .unwrap();
    assert_eq!(ask(&t, HOST).await, 404);
    assert!(!on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
}

#[tokio::test]
async fn whoami_tells_the_dns_entries_to_make() {
    let t = on();
    let a = t.workspace("A", all_rights()).await;
    let who = t.api(&a, "GET", "/v1/whoami", vec![]).await.json();
    assert_eq!(
        who["own_domains"],
        json!({"records": [{"type": "A", "value": V4}, {"type": "AAAA", "value": V6}], "cname": "publish.test"})
    );
}

#[tokio::test]
async fn a_domain_waits_until_its_dns_points_here_then_serves_the_app() {
    let t = on();
    let a = t.workspace("A", all_rights()).await;
    deploy(&t, &a, "site", OPEN_TOML, "").await;
    // stored, but nothing in DNS yet: waiting, with the entries to make and the sentence that says what to do
    let r = set(&t, &a, "site", "Travel.Example.TEST.").await;
    assert_eq!(r.status, 200, "{}", r.text());
    let d = r.json()["domain"].clone();
    assert_eq!(d["host"], HOST);
    assert_eq!(d["url"], format!("https://{HOST}"));
    assert_eq!(d["status"], "waiting");
    let code = orch_publish::domains::proof_value(&t.st, HOST, &a.0);
    assert!(
        code.starts_with("orch-publish=") && code.len() == 13 + 32,
        "{code}"
    );
    assert_eq!(
        d["records"],
        json!([
            {"type": "TXT", "name": format!("_orch-publish.{HOST}"), "value": code},
            {"type": "A", "name": HOST, "value": V4},
            {"type": "AAAA", "name": HOST, "value": V6},
        ])
    );
    let p = d["problem"].as_str().unwrap();
    assert!(
        p.contains("not confirmed as yours yet")
            && p.contains(&code)
            && p.contains("_orch-publish.travel.example.test"),
        "{p}"
    );
    // the proof is there, the address entry not yet
    prove(&t, &a, HOST);
    age_check(&t, HOST);
    let r = t
        .api(&a, "POST", "/v1/apps/site/domain/check", vec![])
        .await;
    let d = r.json()["domain"].clone();
    assert_eq!(d["status"], "waiting");
    let p = d["problem"].as_str().unwrap();
    assert!(p.contains("has no DNS entry yet") && p.contains(V4), "{p}");
    // the default link stays the app's address
    assert_eq!(r.json()["url"], "https://publish.test/a/site");
    // not served and no https while it waits: nothing of publish answers on the name either
    let p = on_host(&t, HOST, "/").await;
    assert_eq!(p.status, 404);
    assert!(!p.text().contains("<h1>site</h1>"));
    assert_eq!(on_host(&t, HOST, "/health").await.status, 404);
    assert_eq!(ask(&t, HOST).await, 404);

    // DNS points somewhere else: still waiting, the other address is named
    dns(&t, HOST, &["198.51.100.7"]);
    age_check(&t, HOST);
    let r = t
        .api(&a, "POST", "/v1/apps/site/domain/check", vec![])
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let d = r.json()["domain"].clone();
    assert_eq!(d["status"], "waiting");
    assert!(
        d["problem"].as_str().unwrap().contains("198.51.100.7"),
        "{d}"
    );
    // one address here and one elsewhere is not enough (the https check could land on the other server)
    dns(&t, HOST, &[V4, "198.51.100.7"]);
    age_check(&t, HOST);
    let r = t
        .api(&a, "POST", "/v1/apps/site/domain/check", vec![])
        .await;
    assert_eq!(r.json()["domain"]["status"], "waiting");
    assert_eq!(on_host(&t, HOST, "/").await.status, 404);

    // DNS points here (IPv4 and IPv6): ready, served on the name with its own origin, and the list shows it
    dns(&t, HOST, &[V4, V6]);
    age_check(&t, HOST);
    let r = t
        .api(&a, "POST", "/v1/apps/site/domain/check", vec![])
        .await;
    let d = r.json()["domain"].clone();
    assert_eq!(d["status"], "ready", "{d}");
    assert!(d["problem"].is_null());
    // verified: the proof entry stays in the list, it is looked up again now and then (ORCH-3687)
    assert_eq!(d["records"].as_array().unwrap().len(), 3, "{d}");
    assert_eq!(d["records"][0]["type"], "TXT", "{d}");
    let p = on_host(&t, "TRAVEL.example.test.:443", "/").await;
    assert_eq!(p.status, 200, "{}", p.text());
    assert!(p.text().contains("<h1>site</h1>"));
    assert!(p.headers.get("content-security-policy").is_none());
    assert_eq!(ask(&t, HOST).await, 200);
    let list = t.api(&a, "GET", "/v1/apps", vec![]).await.json();
    assert_eq!(list["items"][0]["domain"]["host"], HOST);
    // the default link still works
    let p = call(&t.public, "GET", "/a/site/", &[], vec![]).await;
    assert_eq!(p.status, 200, "{}", p.text());
}

#[tokio::test]
async fn only_the_app_answers_on_its_domain() {
    let (t, a) = ready().await;
    // the API, the file pages, the page assets and the proxy's question do not exist on the name
    for path in [
        "/v1/whoami",
        "/v1/apps",
        "/_/style.css",
        "/health",
        "/_/ask-domain?domain=x.example.test",
    ] {
        let auth = format!("Bearer {}", a.1);
        let r = call(
            &t.public,
            "GET",
            path,
            &[
                ("host", HOST),
                ("x-orch-workspace", &a.0),
                ("authorization", &auth),
            ],
            vec![],
        )
        .await;
        assert_eq!(r.status, 404, "{path}: {}", r.text());
    }
    // a forwarded-host header never picks the app: only the Host counts
    let r = call(
        &t.public,
        "GET",
        "/",
        &[("host", "publish.test"), ("x-forwarded-host", HOST)],
        vec![],
    )
    .await;
    assert!(!r.text().contains("<h1>site</h1>"));
    // a name that only contains or ends like the domain is not the domain
    for other in [
        "evil-travel.example.test",
        "travel.example.test.evil.test",
        "x.travel.example.test",
    ] {
        let r = on_host(&t, other, "/").await;
        assert!(!r.text().contains("<h1>site</h1>"), "{other}");
    }
}

#[tokio::test]
async fn only_the_owning_workspace_changes_a_domain() {
    let (t, a) = ready().await;
    let b = t.workspace("B", all_rights()).await;
    deploy(&t, &b, "other", OPEN_TOML, "").await;
    dns(&t, "b.example.test", &[V4]);
    // B cannot set, check or remove the domain of A's app (the app does not exist for B)
    assert_eq!(set(&t, &b, "site", "b.example.test").await.status, 404);
    assert_eq!(
        t.api(&b, "POST", "/v1/apps/site/domain/check", vec![])
            .await
            .status,
        404
    );
    assert_eq!(
        t.api(&b, "DELETE", "/v1/apps/site/domain", vec![])
            .await
            .status,
        404
    );
    // B cannot take A's name for its own app, and A cannot use one name for two apps
    let r = set(&t, &b, "other", HOST).await;
    assert_eq!(r.status, 409, "{}", r.text());
    deploy(&t, &a, "second", OPEN_TOML, "").await;
    assert_eq!(set(&t, &a, "second", HOST).await.status, 409);
    // no token, a wrong token, a workspace without the apps right: refused
    let r = call(
        &t.public,
        "PUT",
        "/v1/apps/site/domain",
        &[],
        b"{\"domain\":\"x.example.test\"}".to_vec(),
    )
    .await;
    assert_eq!(r.status, 401);
    assert_eq!(
        set(
            &t,
            &(a.0.clone(), "orp_wrong".into()),
            "site",
            "x.example.test"
        )
        .await
        .status,
        401
    );
    let c = t
        .workspace("C", json!({"files": true, "apps": false}))
        .await;
    assert_eq!(set(&t, &c, "site", "x.example.test").await.status, 403);
    // nothing changed for A
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
    assert_eq!(ask(&t, HOST).await, 200);
    // the admin listener does not offer the workspace routes, the public one not the admin route
    assert_eq!(
        t.adm("DELETE", "/v1/apps/site/domain", json!(null))
            .await
            .status,
        404
    );
    let r = call(
        &t.public,
        "DELETE",
        "/admin/api/apps/site/domain",
        &[("x-orch-admin", ADMIN)],
        vec![],
    )
    .await;
    assert_eq!(r.status, 404);
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
}

#[tokio::test]
async fn names_of_the_server_and_addresses_are_refused() {
    let t = setup_with(|c| {
        c.domain_ips = vec![ip(V4)];
        c.private_url = Some("http://publish.internal".into());
        c.private_listen = Some("127.0.0.1:0".into());
        c.domain_reserved = vec!["relay.example.test".into(), ".corp.test".into()];
        c.frame_url = Some("https://view.frames.test".into());
        c.app_hosts = vec![AppHost {
            host: "operator.example.test".into(),
            app: "x".into(),
            workspace: "ws_x".into(),
        }];
    });
    *t.st.dns_fixed.lock().unwrap() = Some(Default::default());
    let a = t.workspace("A", all_rights()).await;
    deploy(&t, &a, "site", OPEN_TOML, "").await;
    for bad in [
        "publish.test",       // the server's own name
        "evil.publish.test",  // and below it
        "publish.internal",   // its private-network name
        "relay.example.test", // the operator's list: one name
        "corp.test",          // the operator's list: a suffix
        "a.b.corp.test",
        "operator.example.test", // a name the operator gave to an app
        "view.frames.test",      // the preview frame's address (ORCH-4147)
        "frames.test",           // and its whole domain
        "other.frames.test",
        "203.0.113.10", // an address
        "localhost",    // one label
        "https://travel.example.test",
        "travel.example.test/path",
        "travel.example.test:8443",
        "*.example.test",
        "tra vel.example.test",
        "-a.example.test",
        "tr\u{e4}vel.example.test",
        "",
    ] {
        dns(&t, bad, &[V4]);
        let r = set(&t, &a, "site", bad).await;
        assert_eq!(r.status, 422, "{bad}: {}", r.text());
        assert_eq!(ask(&t, bad).await, 404, "{bad}");
    }
    assert!(set(&t, &a, "site", "{").await.status == 422);
    let r = t
        .api(&a, "PUT", "/v1/apps/site/domain", b"not json".to_vec())
        .await;
    assert_eq!(r.status, 422);
    // a name that only looks like a reserved one is fine
    dns(&t, "notcorp.test", &[V4]);
    assert_eq!(set(&t, &a, "site", "notcorp.test").await.status, 200);
}

#[tokio::test]
async fn the_question_is_answered_only_on_this_machine() {
    let (t, _a) = ready().await;
    let local = [("host", "127.0.0.1:8102")];
    assert_eq!(ask_as(&t, HOST, Some("127.0.0.1:50000"), &local).await, 200);
    assert_eq!(
        ask_as(&t, HOST, Some("[::1]:50000"), &[("host", "[::1]:8102")]).await,
        200
    );
    assert_eq!(
        ask_as(
            &t,
            HOST,
            Some("127.0.0.1:50000"),
            &[("host", "localhost:8102")]
        )
        .await,
        200
    );
    // a caller from elsewhere, or one whose address is not known
    assert_eq!(
        ask_as(&t, HOST, Some("198.51.100.7:50000"), &local).await,
        404
    );
    assert_eq!(ask_as(&t, HOST, None, &local).await, 404);
    assert_eq!(
        ask_as(
            &t,
            HOST,
            Some("198.51.100.7:50000"),
            &[("host", "localhost")]
        )
        .await,
        404
    );
    // a visitor's request that the proxy passed on (it comes from loopback too)
    for fwd in [
        ("x-forwarded-for", "198.51.100.7"),
        ("forwarded", "for=198.51.100.7"),
        ("via", "1.1 caddy"),
        ("x-forwarded-host", "publish.test"),
    ] {
        assert_eq!(
            ask_as(&t, HOST, Some("127.0.0.1:50000"), &[local[0], fwd]).await,
            404,
            "{fwd:?}"
        );
    }
    // asked under the public name or an app's name
    assert_eq!(
        ask_as(
            &t,
            HOST,
            Some("127.0.0.1:50000"),
            &[("host", "publish.test")]
        )
        .await,
        404
    );
    assert_eq!(
        ask_as(&t, HOST, Some("127.0.0.1:50000"), &[("host", HOST)]).await,
        404
    );
    assert_eq!(ask_as(&t, HOST, Some("127.0.0.1:50000"), &[]).await, 404);
}

#[tokio::test]
async fn https_only_for_stored_names_of_live_public_apps_whose_dns_points_here() {
    let (t, a) = ready().await;
    assert_eq!(ask(&t, HOST).await, 200);
    assert_eq!(ask(&t, "TRAVEL.example.test.").await, 200);
    // names nobody stored, also when their DNS points here; no name; not a name
    dns(&t, "free.example.test", &[V4]);
    for none in [
        "free.example.test",
        "x.travel.example.test",
        "example.test",
        "",
        "203.0.113.10",
        "a b",
    ] {
        assert_eq!(ask(&t, none).await, 404, "{none}");
    }
    let r = call(
        &t.public,
        "GET",
        "/_/ask-domain",
        &[("host", "127.0.0.1:8102")],
        vec![],
    )
    .await;
    assert_eq!(r.status, 404);

    // the DNS moved away: the next look says no (the last answer stands for a minute)
    dns(&t, HOST, &["198.51.100.7"]);
    assert_eq!(ask(&t, HOST).await, 200);
    age_check(&t, HOST);
    assert_eq!(ask(&t, HOST).await, 404);
    assert_eq!(ask(&t, HOST).await, 404);
    dns(&t, HOST, &[V4]);
    age_check(&t, HOST);
    assert_eq!(ask(&t, HOST).await, 200);

    // the app turns private-network only: no https, nothing on the name
    let r = t.api(&a, "PATCH", "/v1/apps/site?auth=1", vec![]).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(
        ask(&t, HOST).await,
        200,
        "a link-only app is still a public-reach app"
    );
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE apps SET reach='private' WHERE name='site'", [])
        .unwrap();
    assert_eq!(ask(&t, HOST).await, 404);
    assert_eq!(on_host(&t, HOST, "/").await.status, 404);
    t.st.db
        .lock()
        .unwrap()
        .execute(
            "UPDATE apps SET reach='public', expires_at='2020-01-01T00:00:00Z' WHERE name='site'",
            [],
        )
        .unwrap();
    assert_eq!(ask(&t, HOST).await, 404, "an expired app");
}

#[tokio::test]
async fn the_last_check_stands_for_a_minute_and_a_question_stores_nothing() {
    let (t, _a) = ready().await;
    // the DNS changed, but the name is not looked up again within the minute
    dns(&t, HOST, &["198.51.100.7"]);
    for _ in 0..5 {
        assert_eq!(ask(&t, HOST).await, 200, "the check of a moment ago stands");
    }
    let before: String =
        t.st.db
            .lock()
            .unwrap()
            .query_row(
                "SELECT checked_at FROM app_domains WHERE host=?1",
                [HOST],
                |r| r.get(0),
            )
            .unwrap();
    assert_eq!(ask(&t, "unknown.example.test").await, 404);
    let rows: i64 =
        t.st.db
            .lock()
            .unwrap()
            .query_row("SELECT COUNT(*) FROM app_domains", [], |r| r.get(0))
            .unwrap();
    assert_eq!(rows, 1, "a question never stores a name");
    let after: String =
        t.st.db
            .lock()
            .unwrap()
            .query_row(
                "SELECT checked_at FROM app_domains WHERE host=?1",
                [HOST],
                |r| r.get(0),
            )
            .unwrap();
    assert_eq!(before, after);
}

#[tokio::test]
async fn removing_replacing_deleting_and_moving_stop_the_name() {
    let (t, a) = ready().await;
    // replace: the old name stops at once, the new one waits for its own check
    let r = set(&t, &a, "site", "new.example.test").await;
    assert_eq!(r.json()["domain"]["status"], "waiting", "{}", r.text());
    assert!(!on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
    assert_eq!(ask(&t, HOST).await, 404);
    assert_eq!(ask(&t, "new.example.test").await, 404);
    // back to the first name, then remove it
    assert_eq!(
        set(&t, &a, "site", HOST).await.json()["domain"]["status"],
        "ready"
    );
    let r = t.api(&a, "DELETE", "/v1/apps/site/domain", vec![]).await;
    assert_eq!(r.status, 204);
    assert_eq!(
        t.api(&a, "DELETE", "/v1/apps/site/domain", vec![])
            .await
            .status,
        204
    );
    // the proxy may still hold https for the name: neither the app nor the publish site answers on it
    for path in ["/", "/health", "/v1/whoami", "/_/style.css"] {
        assert_eq!(on_host(&t, HOST, path).await.status, 404, "{path}");
    }
    assert_eq!(ask(&t, HOST).await, 404);
    assert_eq!(
        t.api(&a, "POST", "/v1/apps/site/domain/check", vec![])
            .await
            .status,
        404
    );
    let list = t.api(&a, "GET", "/v1/apps", vec![]).await.json();
    assert!(list["items"][0]["domain"].is_null());

    // the admin takes a domain away
    set(&t, &a, "site", HOST).await;
    assert_eq!(
        t.adm("DELETE", "/admin/api/apps/site/domain", json!(null))
            .await
            .status,
        204
    );
    assert_eq!(
        t.adm("DELETE", "/admin/api/apps/site/domain", json!(null))
            .await
            .status,
        404
    );
    let r = call(
        &t.admin,
        "DELETE",
        "/admin/api/apps/site/domain",
        &[],
        vec![],
    )
    .await;
    assert_eq!(r.status, 401);
    assert_eq!(ask(&t, HOST).await, 404);

    // a move to another workspace takes the domain along with the old workspace's other keys
    set(&t, &a, "site", HOST).await;
    let b = t.workspace("B", all_rights()).await;
    let r = t
        .adm(
            "GET",
            &format!("/admin/api/apps/site/move?to={}", b.0),
            json!(null),
        )
        .await;
    assert_eq!(r.json()["domain_removed"], HOST, "{}", r.text());
    assert_eq!(ask(&t, HOST).await, 200, "a preview changes nothing");
    let r = t
        .adm("POST", "/admin/api/apps/site/move", json!({"to": b.0}))
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(ask(&t, HOST).await, 404);
    assert_eq!(on_host(&t, HOST, "/").await.status, 404);
    assert_eq!(on_host(&t, HOST, "/health").await.status, 404);
    // the new owner adds it again, with a proof of its own; deleting the app frees the name for someone else
    assert_eq!(
        set(&t, &b, "site", HOST).await.json()["domain"]["status"],
        "waiting"
    );
    prove(&t, &b, HOST);
    age_check(&t, HOST);
    let r = t
        .api(&b, "POST", "/v1/apps/site/domain/check", vec![])
        .await;
    assert_eq!(r.json()["domain"]["status"], "ready", "{}", r.text());
    assert_eq!(
        t.api(&b, "DELETE", "/v1/apps/site", vec![]).await.status,
        204
    );
    assert_eq!(ask(&t, HOST).await, 404);
    assert_eq!(on_host(&t, HOST, "/health").await.status, 404);
    deploy(&t, &a, "again", OPEN_TOML, "").await;
    assert_eq!(set(&t, &a, "again", HOST).await.status, 200);
}

#[tokio::test]
async fn a_stale_row_never_serves_an_app_that_changed_hands() {
    let (t, a) = ready().await;
    let b = t.workspace("B", all_rights()).await;
    // as if the row outlived a change of owner: the name answers nothing and gets no https
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE apps SET workspace=?1 WHERE name='site'", [&b.0])
        .unwrap();
    let p = on_host(&t, HOST, "/").await;
    assert_eq!(p.status, 404);
    assert!(!p.text().contains("<h1>site</h1>"));
    assert_eq!(ask(&t, HOST).await, 404);
    let list = t.api(&b, "GET", "/v1/apps", vec![]).await.json();
    assert!(list["items"][0]["domain"].is_null(), "{list}");
    // the new owner setting the same name starts from an unverified row of its own: A's proof is not B's
    let r = set(&t, &b, "site", HOST).await;
    assert_eq!(r.json()["domain"]["status"], "waiting", "{}", r.text());
    assert!(
        r.text().contains("not confirmed as yours yet"),
        "{}",
        r.text()
    );
    assert_eq!(ask(&t, HOST).await, 404);
    let _ = a;
}

#[tokio::test]
async fn a_link_only_app_keeps_its_link_on_its_domain_and_private_reach_gets_none() {
    let t = setup_with(|c| {
        c.domain_ips = vec![ip(V4)];
        c.private_listen = Some("127.0.0.1:0".into());
        c.private_url = Some("http://publish.internal".into());
    });
    *t.st.dns_fixed.lock().unwrap() = Some(Default::default());
    let a = t.workspace("A", all_rights()).await;
    let d = deploy(&t, &a, "site", LINK_TOML, "").await;
    let token = d.json()["view_token"].as_str().unwrap().to_string();
    dns(&t, HOST, &[V4]);
    prove(&t, &a, HOST);
    assert_eq!(
        set(&t, &a, "site", HOST).await.json()["domain"]["status"],
        "ready"
    );
    let p = on_host(&t, HOST, "/").await;
    assert_eq!(p.status, 401, "{}", p.text());
    let p = on_host(&t, HOST, &format!("/?token={token}")).await;
    assert_eq!(p.status, 302);
    assert_eq!(p.headers["location"], format!("https://{HOST}/"));
    // an app on the private network cannot get a domain
    let toml = "name = \"inner\"\nstack = \"static\"\nabout = \"x\"\nreach = \"private\"\n";
    let body = bundle(&[("app.toml", toml), ("index.html", "x")]);
    let r = t.api(&a, "PUT", "/v1/apps/inner", body).await;
    assert_eq!(r.status, 200, "{}", r.text());
    dns(&t, "inner.example.test", &[V4]);
    let r = set(&t, &a, "inner", "inner.example.test").await;
    assert_eq!(r.status, 422, "{}", r.text());
    assert!(r.text().contains("reach public"));
}

#[test]
fn the_dns_sentence_names_what_to_change() {
    use orch_publish::domains::problem;
    let want = [ip(V4), ip(V6)];
    assert_eq!(problem(&want, "a.example.test", &[ip(V4)]), None);
    assert_eq!(problem(&want, "a.example.test", &[ip(V6), ip(V4)]), None);
    // an IPv4 address written as IPv6 is the same address
    assert_eq!(
        problem(&want, "a.example.test", &[ip("::ffff:203.0.113.10")]),
        None
    );
    let p = problem(&want, "a.example.test", &[]).unwrap();
    assert!(p.starts_with("a.example.test has no DNS entry yet."), "{p}");
    let p = problem(&want, "a.example.test", &[ip(V4), ip("2001:db8::bad")]).unwrap();
    assert!(
        p.contains("2001:db8::bad") && !p.contains("points to 203.0.113.10,"),
        "{p}"
    );
}

/// The server as `main` starts it (a real socket, the caller's address taken from the connection).
#[tokio::test]
async fn the_running_server_answers_the_question_from_loopback() {
    let (t, _a) = ready().await;
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = l.local_addr().unwrap().port();
    let app = t
        .public
        .clone()
        .into_make_service_with_connect_info::<SocketAddr>();
    tokio::spawn(async move { axum::serve(l, app).await });
    let get = |domain: &'static str, fwd: bool| {
        let mut b = Request::get(format!(
            "http://127.0.0.1:{port}/_/ask-domain?domain={domain}"
        ));
        if fwd {
            b = b.header("x-forwarded-for", "198.51.100.7");
        }
        t.st.http.request(b.body(Body::empty()).unwrap())
    };
    assert_eq!(get(HOST, false).await.unwrap().status(), 200);
    assert_eq!(get("free.example.test", false).await.unwrap().status(), 404);
    assert_eq!(get(HOST, true).await.unwrap().status(), 404);
}

/// A name that points at this server is not enough: only the workspace whose code is in the name's DNS gets it.
#[tokio::test]
async fn a_name_that_points_here_cannot_be_taken_without_the_proof() {
    let t = on();
    let a = t.workspace("A", all_rights()).await;
    let b = t.workspace("B", all_rights()).await;
    deploy(&t, &a, "site", OPEN_TOML, "").await;
    deploy(&t, &b, "other", OPEN_TOML, "").await;
    // someone's name already points at this server (another site on it, or a domain its app gave up)
    dns(&t, HOST, &[V4, V6]);
    let r = set(&t, &b, "other", HOST).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["domain"]["status"], "waiting");
    assert_eq!(ask(&t, HOST).await, 404);
    assert!(!on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>other</h1>"));
    // B waiting on the name does not keep its owner out: A sets the same name and proves it
    let ra = set(&t, &a, "site", HOST).await;
    assert_eq!(ra.status, 200, "{}", ra.text());
    let code = |r: &Resp| {
        r.json()["domain"]["records"][0]["value"]
            .as_str()
            .unwrap()
            .to_string()
    };
    let (code_a, code_b) = (code(&ra), code(&r));
    assert_ne!(code_a, code_b, "one code per workspace");
    let other_name = orch_publish::domains::proof_value(&t.st, "b.example.test", &a.0);
    assert_ne!(code_a, other_name, "one code per name");
    prove(&t, &a, HOST);
    // A's code in DNS does nothing for B
    age_check(&t, HOST);
    let r = t
        .api(&b, "POST", "/v1/apps/other/domain/check", vec![])
        .await;
    assert_eq!(r.json()["domain"]["status"], "waiting", "{}", r.text());
    assert_eq!(ask(&t, HOST).await, 404, "nobody is verified yet");
    let r = t
        .api(&a, "POST", "/v1/apps/site/domain/check", vec![])
        .await;
    assert_eq!(r.json()["domain"]["status"], "ready", "{}", r.text());
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
    assert_eq!(ask(&t, HOST).await, 200);
    // from now on the name is A's: B is told so, also when B's own code shows up in DNS later
    assert_eq!(set(&t, &b, "other", HOST).await.status, 409);
    t.st.dns_fixed.lock().unwrap().as_mut().unwrap().txt.insert(
        orch_publish::domains::proof_name(HOST),
        vec![code_a.clone(), code_b.clone()],
    );
    age_check(&t, HOST);
    let r = t
        .api(&b, "POST", "/v1/apps/other/domain/check", vec![])
        .await;
    let d = r.json()["domain"].clone();
    assert_eq!(d["status"], "waiting", "{d}");
    assert!(
        d["problem"]
            .as_str()
            .unwrap()
            .contains("already used by another app"),
        "{d}"
    );
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
    // B never sees A's code: it is only in A's own list
    let list = t.api(&b, "GET", "/v1/apps", vec![]).await.text();
    assert!(!list.contains(&code_a), "{list}");
}

/// With own domains on, the proxy passes every name on: the publish site answers under its own name only.
#[tokio::test]
async fn the_publish_site_answers_only_under_its_own_name() {
    let (t, _a) = ready().await;
    for own in [
        "publish.test",
        "PUBLISH.test.:443",
        "127.0.0.1:8102",
        "[::1]:8102",
        "localhost:8102",
        "publish",
    ] {
        assert_eq!(on_host(&t, own, "/health").await.status, 200, "{own}");
    }
    let r = call(&t.public, "GET", "/health", &[], vec![]).await;
    assert_eq!(r.status, 200, "no Host at all");
    for foreign in [
        "never-stored.example.test",
        "x.travel.example.test",
        "publish.test.evil.test",
        "sub.publish.test",
    ] {
        for path in [
            "/",
            "/health",
            "/v1/whoami",
            "/f/abc",
            "/_/style.css",
            "/onboarding.sh",
        ] {
            assert_eq!(
                on_host(&t, foreign, path).await.status,
                404,
                "{foreign}{path}"
            );
        }
    }
    // while own domains are off nothing changes: any name reaches the publish site as before
    let off = setup();
    assert_eq!(
        on_host(&off, "never-stored.example.test", "/health")
            .await
            .status,
        200
    );
}

#[tokio::test]
async fn setting_the_same_name_again_does_not_look_it_up_again_at_once() {
    let (t, a) = ready().await;
    let checked = |t: &T| -> String {
        t.st.db
            .lock()
            .unwrap()
            .query_row(
                "SELECT checked_at FROM app_domains WHERE host=?1",
                [HOST],
                |r| r.get(0),
            )
            .unwrap()
    };
    // an old check time that is still "a moment ago" for the server would be rewritten by a new look
    let now = chrono::Utc::now() - chrono::Duration::seconds(2);
    let stamp = now.format("%Y-%m-%dT%H:%M:%SZ").to_string();
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE app_domains SET checked_at=?1", [&stamp])
        .unwrap();
    dns(&t, HOST, &["198.51.100.7"]);
    let r = set(&t, &a, "site", HOST).await;
    assert_eq!(r.json()["domain"]["status"], "ready", "{}", r.text());
    assert_eq!(checked(&t), stamp);
    let r = t
        .api(&a, "POST", "/v1/apps/site/domain/check", vec![])
        .await;
    assert_eq!(r.json()["domain"]["status"], "ready", "{}", r.text());
    assert_eq!(checked(&t), stamp);
}

#[tokio::test]
async fn a_workspace_stores_only_a_few_new_names_an_hour() {
    let t = on();
    let a = t.workspace("A", all_rights()).await;
    let b = t.workspace("B", all_rights()).await;
    deploy(&t, &a, "site", OPEN_TOML, "").await;
    deploy(&t, &b, "other", OPEN_TOML, "").await;
    let n = orch_publish::domains::NEW_NAMES_PER_HOUR;
    for i in 0..n {
        let r = set(&t, &a, "site", &format!("n{i}.example.test")).await;
        assert_eq!(r.status, 200, "{}", r.text());
    }
    // the same name again is no new name
    let last = format!("n{}.example.test", n - 1);
    assert_eq!(set(&t, &a, "site", &last).await.status, 200);
    let r = set(&t, &a, "site", "one-more.example.test").await;
    assert_eq!(r.status, 429, "{}", r.text());
    assert!(r.text().contains("Try again in an hour"), "{}", r.text());
    // nothing was stored for the refused name
    assert_eq!(
        t.st.db
            .lock()
            .unwrap()
            .query_row(
                "SELECT count(*) FROM app_domains WHERE host='one-more.example.test'",
                [],
                |r| r.get::<_, i64>(0)
            )
            .unwrap(),
        0
    );
    // another workspace has its own count
    let r = set(&t, &b, "other", "b.example.test").await;
    assert_eq!(r.status, 200, "{}", r.text());
}

/// ORCH-3687: a verified name whose TXT proof is gone (the domain lapsed, a new holder points it here) stops
/// being served after the re-checks of the hourly sweep, and another workspace with a valid proof can then
/// claim it.
#[tokio::test]
async fn a_name_whose_proof_is_gone_stops_after_the_rechecks_and_another_workspace_can_claim_it() {
    let (t, a) = ready().await;
    let b = t.workspace("B", all_rights()).await;
    deploy(&t, &b, "other", OPEN_TOML, "").await;
    // the domain lapses; the new holder keeps it pointed at this server, A's proof entry is gone
    unprove(&t, HOST);
    // the proof was just looked up: the sweep does not look again before it is due
    orch_publish::domains::recheck_proofs(&t.st).await;
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
    let d = domain_of(&t, &a).await;
    assert_eq!(d["status"], "ready", "{d}");
    // the misses before the last: still A's and served, but A is told to put the entry back, and no new https
    for _ in 1..orch_publish::domains::PROOF_MISSES {
        age_proof(&t, HOST);
        orch_publish::domains::recheck_proofs(&t.st).await;
        assert!(on_host(&t, HOST, "/")
            .await
            .text()
            .contains("<h1>site</h1>"));
        let d = domain_of(&t, &a).await;
        assert_eq!(d["status"], "waiting", "{d}");
        assert!(
            d["problem"]
                .as_str()
                .unwrap()
                .contains("no longer has its TXT entry"),
            "{d}"
        );
        assert_eq!(ask(&t, HOST).await, 404);
    }
    // B, which holds the name now, cannot claim it yet: A still holds it
    prove(&t, &b, HOST);
    unprove(&t, HOST);
    assert_eq!(set(&t, &b, "other", HOST).await.status, 409);
    // the last miss: the name is no longer A's, nothing is served on it, no https
    age_proof(&t, HOST);
    orch_publish::domains::recheck_proofs(&t.st).await;
    let p = on_host(&t, HOST, "/").await;
    assert_eq!(p.status, 404, "{}", p.text());
    assert!(!p.text().contains("<h1>site</h1>"));
    assert_eq!(ask(&t, HOST).await, 404);
    let d = domain_of(&t, &a).await;
    assert_eq!(d["status"], "waiting", "{d}");
    assert!(
        d["problem"]
            .as_str()
            .unwrap()
            .contains("is no longer this app's"),
        "{d}"
    );
    assert_eq!(d["records"][0]["type"], "TXT", "{d}");
    // B proves it holds the name and claims it: served as B's app from then on
    prove(&t, &b, HOST);
    let r = set(&t, &b, "other", HOST).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["domain"]["status"], "ready", "{}", r.text());
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>other</h1>"));
    assert_eq!(ask(&t, HOST).await, 200);
    // A's old row cannot take it back without its own proof
    age_check(&t, HOST);
    let r = t
        .api(&a, "POST", "/v1/apps/site/domain/check", vec![])
        .await;
    assert_eq!(r.json()["domain"]["status"], "waiting", "{}", r.text());
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>other</h1>"));
}

/// ORCH-3687: when the proof entry holds another workspace's code and no longer the holder's, the name changed
/// hands: that workspace takes it at once. With both codes in DNS the holder keeps it.
#[tokio::test]
async fn a_workspace_whose_code_replaced_the_holders_takes_the_name_at_once() {
    let (t, a) = ready().await;
    let b = t.workspace("B", all_rights()).await;
    deploy(&t, &b, "other", OPEN_TOML, "").await;
    prove(&t, &b, HOST);
    let r = set(&t, &b, "other", HOST).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["domain"]["status"], "ready", "{}", r.text());
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>other</h1>"));
    let d = domain_of(&t, &a).await;
    assert_eq!(d["status"], "waiting", "{d}");
    assert!(
        d["problem"]
            .as_str()
            .unwrap()
            .contains("another workspace proved"),
        "{d}"
    );
    // a "check again" of a row that waits takes the name over the same way
    prove(&t, &a, HOST);
    age_check(&t, HOST);
    let r = t
        .api(&a, "POST", "/v1/apps/site/domain/check", vec![])
        .await;
    assert_eq!(r.json()["domain"]["status"], "ready", "{}", r.text());
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
    // a workspace with no code in DNS frees nothing
    let c = t.workspace("C", all_rights()).await;
    deploy(&t, &c, "third", OPEN_TOML, "").await;
    assert_eq!(set(&t, &c, "third", HOST).await.status, 409);
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
}

/// ORCH-3687: a proof missed for a while (a broken resolver, an entry put back) is fine: found again, the count
/// starts over. The proxy's question looks the proof up too once it is due.
#[tokio::test]
async fn a_proof_that_comes_back_in_time_keeps_the_name() {
    let (t, a) = ready().await;
    unprove(&t, HOST);
    for _ in 1..orch_publish::domains::PROOF_MISSES {
        age_proof(&t, HOST);
        age_check(&t, HOST);
        assert_eq!(ask(&t, HOST).await, 404);
    }
    prove(&t, &a, HOST);
    age_proof(&t, HOST);
    age_check(&t, HOST);
    assert_eq!(ask(&t, HOST).await, 200);
    let d = domain_of(&t, &a).await;
    assert_eq!(d["status"], "ready", "{d}");
    // the count started over: one more miss does not take the name away
    unprove(&t, HOST);
    age_proof(&t, HOST);
    orch_publish::domains::recheck_proofs(&t.st).await;
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
}

/// ORCH-3687: a lookup no resolver answered says nothing about the name: it never counts as a missed proof.
#[tokio::test]
async fn a_failed_proof_lookup_never_takes_the_name_away() {
    let (t, a) = ready().await;
    t.st.dns_fixed
        .lock()
        .unwrap()
        .as_mut()
        .unwrap()
        .txt_fail
        .insert(orch_publish::domains::proof_name(HOST));
    for _ in 0..orch_publish::domains::PROOF_MISSES + 1 {
        age_proof(&t, HOST);
        orch_publish::domains::recheck_proofs(&t.st).await;
    }
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
    let d = domain_of(&t, &a).await;
    assert_eq!(d["status"], "ready", "{d}");
}

/// ORCH-3687: after a miss, the owner's "check again" looks the proof up at once: found, the problem clears;
/// still missing, it counts nothing (only the due lookups count).
#[tokio::test]
async fn check_again_clears_a_missed_proof_at_once_and_never_counts_one() {
    let (t, a) = ready().await;
    unprove(&t, HOST);
    age_proof(&t, HOST);
    orch_publish::domains::recheck_proofs(&t.st).await;
    assert_eq!(domain_of(&t, &a).await["status"], "waiting");
    let proof_at = || -> String {
        t.st.db
            .lock()
            .unwrap()
            .query_row(
                "SELECT proof_checked_at FROM app_domains WHERE host=?1",
                [HOST],
                |r| r.get(0),
            )
            .unwrap()
    };
    // the last due lookup an hour ago (not due again yet), so a moved timer shows
    t.st.db
        .lock()
        .unwrap()
        .execute(
            "UPDATE app_domains SET proof_checked_at=strftime('%Y-%m-%dT%H:%M:%SZ','now','-1 hour')",
            [],
        )
        .unwrap();
    let before = proof_at();
    for _ in 0..orch_publish::domains::PROOF_MISSES + 1 {
        age_check(&t, HOST);
        let r = t
            .api(&a, "POST", "/v1/apps/site/domain/check", vec![])
            .await;
        assert_eq!(r.json()["domain"]["status"], "waiting", "{}", r.text());
    }
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
    // pressing "check again" never puts off the next due lookup
    assert_eq!(proof_at(), before);
    prove(&t, &a, HOST);
    age_check(&t, HOST);
    let r = t
        .api(&a, "POST", "/v1/apps/site/domain/check", vec![])
        .await;
    assert_eq!(r.json()["domain"]["status"], "ready", "{}", r.text());
    assert_eq!(ask(&t, HOST).await, 200);
}

/// ORCH-3687: with the holder's code still next to the claimant's, the claimant is told what to take out.
#[tokio::test]
async fn both_codes_in_the_entry_keep_the_holder_and_say_so() {
    let (t, a) = ready().await;
    let b = t.workspace("B", all_rights()).await;
    deploy(&t, &b, "other", OPEN_TOML, "").await;
    t.st.dns_fixed.lock().unwrap().as_mut().unwrap().txt.insert(
        orch_publish::domains::proof_name(HOST),
        vec![
            orch_publish::domains::proof_value(&t.st, HOST, &a.0),
            orch_publish::domains::proof_value(&t.st, HOST, &b.0),
        ],
    );
    let r = set(&t, &b, "other", HOST).await;
    assert_eq!(r.status, 409, "{}", r.text());
    assert!(r.text().contains("next to yours"), "{}", r.text());
    assert!(on_host(&t, HOST, "/")
        .await
        .text()
        .contains("<h1>site</h1>"));
}

#[tokio::test]
async fn a_host_the_name_check_refuses_gets_nothing_not_the_publish_site() {
    let (t, _a) = ready().await;
    // a bad port, `_`, one label or other junk: closed (404 on every path), never the publish site or the app
    for bad in [
        "travel.example.test:99999",
        "a_b.example.test",
        "publish:99999",
        "a_b",
        "travel.example.test:",
        "travel..example.test",
        "-x.example.test",
        ":443",
        ":",
    ] {
        for path in ["/", "/health", "/v1/whoami", "/_/style.css"] {
            let r = on_host(&t, bad, path).await;
            assert_eq!(r.status, 404, "{bad}{path}");
            assert!(!r.text().contains("<h1>site</h1>"), "{bad}{path}");
        }
    }
    // an address, localhost or one plain label still reaches the publish server itself
    for ok in [
        "127.0.0.1:8411",
        "[::1]:8411",
        "localhost",
        "localhost:8411",
        "localhost.",
        "publish",
    ] {
        assert_eq!(on_host(&t, ok, "/health").await.status, 200, "{ok}");
    }
    // a Host that is not plain text is not "no Host"
    let raw = Request::builder()
        .uri("/health")
        .header(
            "host",
            axum::http::HeaderValue::from_bytes(b"caf\xe9.example.test").unwrap(),
        )
        .body(Body::empty())
        .unwrap();
    assert_eq!(t.public.clone().oneshot(raw).await.unwrap().status(), 404);
}

#[tokio::test]
async fn a_workspace_that_lost_the_apps_right_can_still_remove_its_domain() {
    let (t, a) = ready().await;
    let r = t
        .adm(
            "PATCH",
            &format!("/admin/api/workspaces/{}", a.0),
            json!({"rights": {"files": true, "apps": false, "permanent": false, "public": false}}),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    // setting and checking still need the right
    assert_eq!(set(&t, &a, "site", HOST).await.status, 403);
    assert_eq!(
        t.api(&a, "POST", "/v1/apps/site/domain/check", vec![])
            .await
            .status,
        403
    );
    // removing does not: the name stops answering
    assert_eq!(
        t.api(&a, "DELETE", "/v1/apps/site/domain", vec![])
            .await
            .status,
        204
    );
    assert_eq!(on_host(&t, HOST, "/").await.status, 404);
    assert_eq!(ask(&t, HOST).await, 404);
}
