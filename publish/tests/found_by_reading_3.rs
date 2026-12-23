//! Faults found by reading publish/src a third time (ORCH-5229). Each test failed before its fix.
mod common;
use common::*;
use serde_json::json;

fn ip(s: &str) -> std::net::IpAddr {
    s.parse().unwrap()
}

/// 1. `health` in app.toml goes into the address the server asks after the start. A value that is no
/// address path (a space in it) made that step panic: the deploy answered 500, and the new version's
/// process and folder stayed behind. It is refused with the other app.toml rules now.
#[tokio::test]
async fn a_health_path_that_is_no_address_is_refused_with_the_other_rules() {
    let t = setup_with(|c| c.health_secs = 3);
    let ws = t.workspace("A", all_rights()).await;
    let toml = "name = \"svc\"\nstack = \"python\"\nstart = \"sleep 4\"\nhealth = \"/he alth\"\n";
    let r = t
        .api(
            &ws,
            "PUT",
            "/v1/apps/svc",
            bundle(&[("app.toml", toml), ("main.py", "")]),
        )
        .await;
    assert_eq!(r.status, 422, "{}", r.text());
    assert_eq!(r.json()["error"], "invalid", "{}", r.text());
    assert!(r.text().contains("health"), "{}", r.text());
    assert!(
        !t.st.cfg.app_root("svc").exists(),
        "a refused first deploy leaves no app folder"
    );
    let list = t.api(&ws, "GET", "/v1/apps", vec![]).await.json();
    assert_eq!(list["items"].as_array().map(Vec::len), Some(0), "{list}");
}

/// 2. A value after `?` that is no number (`limit`, `days`, `size`) was answered by the web framework itself:
/// 400 with one line of plain text. contracts/common.md: errors are always `{"error", "message"}`, bad input
/// is `422 invalid`.
#[tokio::test]
async fn a_bad_value_in_the_query_is_answered_in_the_api_error_form() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    for (method, uri, body) in [
        ("GET", "/v1/files?limit=many", vec![]),
        ("GET", "/v1/apps?limit=-1", vec![]),
        ("POST", "/v1/files?days=soon", vector_blob()),
        ("POST", "/v1/files?size=big", vector_blob()),
        ("PATCH", "/v1/apps/none?days=x", vec![]),
    ] {
        let r = t.api(&ws, method, uri, body).await;
        assert_eq!(r.status, 422, "{method} {uri}: {}", r.text());
        let j = r.json();
        assert_eq!(j["error"], "invalid", "{method} {uri}: {j}");
        assert!(
            j["message"].as_str().is_some_and(|m| m.contains('?')),
            "{method} {uri}: {j}"
        );
    }
    for uri in [
        "/admin/api/files?limit=many",
        "/admin/api/workspaces?limit=x",
        "/admin/api/apps?limit=1.5",
    ] {
        let r = t.adm("GET", uri, json!(null)).await;
        assert_eq!(r.status, 422, "{uri}: {}", r.text());
        assert_eq!(r.json()["error"], "invalid", "{uri}");
    }
    // good values still work
    let r = t.api(&ws, "GET", "/v1/files?limit=5", vec![]).await;
    assert_eq!(r.status, 200, "{}", r.text());
    let r = t.api(&ws, "POST", "/v1/files?days=3", vector_blob()).await;
    assert_eq!(r.status, 201, "{}", r.text());
}

/// 3. An app with an own domain that is switched to the private network: nothing answers on the name any
/// more (and the proxy gets no https for it), but the app's `domain` still said `ready` with no problem.
#[tokio::test]
async fn an_own_domain_is_not_ready_while_the_app_is_on_the_private_network() {
    const HOST: &str = "travel.example.test";
    const V4: &str = "203.0.113.10";
    let t = setup_with(|c| {
        c.domain_ips = vec![ip(V4)];
        c.private_listen = Some("127.0.0.1:0".into());
        c.private_url = Some("http://publish.internal".into());
    });
    {
        let mut dns = orch_publish::domains::FixedDns::default();
        dns.addrs.insert(HOST.into(), vec![ip(V4)]);
        *t.st.dns_fixed.lock().unwrap() = Some(dns);
    }
    let ws = t.workspace("A", all_rights()).await;
    let toml = "name = \"site\"\nstack = \"static\"\nauth = false\n";
    let r = t
        .api(
            &ws,
            "PUT",
            "/v1/apps/site",
            bundle(&[("app.toml", toml), ("index.html", "<h1>site</h1>")]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    t.st.dns_fixed
        .lock()
        .unwrap()
        .as_mut()
        .unwrap()
        .txt
        .insert(
            orch_publish::domains::proof_name(HOST),
            vec![orch_publish::domains::proof_value(&t.st, HOST, &ws.0)],
        );
    let r = t
        .api(
            &ws,
            "PUT",
            "/v1/apps/site/domain",
            json!({"domain": HOST}).to_string().into_bytes(),
        )
        .await;
    assert_eq!(r.json()["domain"]["status"], "ready", "{}", r.text());

    let r = t
        .api(&ws, "PATCH", "/v1/apps/site?reach=private", vec![])
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let on_name = call(&t.public, "GET", "/", &[("host", HOST)], vec![]).await;
    assert_eq!(on_name.status, 404, "nothing answers on the name");
    for d in [
        r.json()["domain"].clone(),
        t.api(&ws, "GET", "/v1/apps", vec![]).await.json()["items"][0]["domain"].clone(),
    ] {
        assert_eq!(d["host"], HOST, "the name stays stored: {d}");
        assert_eq!(d["status"], "waiting", "{d}");
        assert!(
            d["problem"].as_str().is_some_and(|p| p.contains("reach")),
            "{d}"
        );
    }

    // back on the internet: the same name is ready again, nothing was lost
    let r = t
        .api(&ws, "PATCH", "/v1/apps/site?reach=public", vec![])
        .await;
    assert_eq!(r.json()["domain"]["status"], "ready", "{}", r.text());
    assert!(r.json()["domain"]["problem"].is_null(), "{}", r.text());
}

/// 4. The word in front of the token is case-insensitive (RFC 9110 11.1): `bearer <token>` was a 401.
#[tokio::test]
async fn the_bearer_word_may_be_written_in_any_case() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    for word in ["Bearer", "bearer", "BEARER"] {
        let auth = format!("{word} {}", ws.1);
        let r = call(
            &t.public,
            "GET",
            "/v1/whoami",
            &[("x-orch-workspace", &ws.0), ("authorization", &auth)],
            vec![],
        )
        .await;
        assert_eq!(r.status, 200, "{word}: {}", r.text());
    }
    // still refused: no word, another word, a wrong token
    for auth in [
        ws.1.clone(),
        format!("Basic {}", ws.1),
        format!("Bearer{}", ws.1),
        "bearer orp_wrong".to_string(),
    ] {
        let r = call(
            &t.public,
            "GET",
            "/v1/whoami",
            &[("x-orch-workspace", &ws.0), ("authorization", &auth)],
            vec![],
        )
        .await;
        assert_eq!(r.status, 401, "{auth}");
    }
}

/// 5. The 503 of a shared file whose store is down had its own form, `{"error": {"code", "message"}}`.
/// contracts/common.md: always `{"error": "<code>", "message": "<plain words>"}`.
#[tokio::test]
async fn the_answer_while_the_store_is_down_has_the_api_error_form() {
    let r = orch_publish::bigfiles::unavailable(true);
    assert_eq!(r.status(), 503);
    assert_eq!(r.headers()["retry-after"], "60");
    let body = axum::body::to_bytes(r.into_body(), 1 << 20).await.unwrap();
    let j: serde_json::Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(j["error"], "temporarily_unavailable", "{j}");
    assert_eq!(j["message"], orch_publish::bigfiles::UNAVAILABLE, "{j}");
}
