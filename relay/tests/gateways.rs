//! Model gateways the relay admin shares, one key per workspace (ORCH-4377).
mod common;
use common::*;
use serde_json::json;

const KEY_A: &str = "gw-key-for-pilatus-0123456789";
const KEY_B: &str = "gw-key-for-home-9876543210";

async fn add_gateway(t: &T) {
    let (s, v) = t
        .admin_json(
            "PUT",
            "/admin/api/gateways/mgmt",
            Some(
                json!({"kind": "anthropic", "url": "https://ai.example.com/",
                "models": {"opus": "claude-opus", "sonnet": "claude-sonnet"},
                "headers": {"X-Team": "orch-dev"}}),
            ),
        )
        .await;
    assert_eq!(s, 200, "{v}");
}

#[tokio::test]
async fn each_workspace_gets_only_its_own_key_and_revoke_removes_it() {
    let t = start().await;
    let (a, b, c) = (
        t.add_ws("Pilatus").await,
        t.add_ws("Home").await,
        t.add_ws("Other").await,
    );
    add_gateway(&t).await;
    // a gateway without keys reaches nobody
    for w in [&a, &b, &c] {
        let (_, snap) = t.call(w, "GET", "/v1/refresh", None).await;
        assert_eq!(snap["credentials"], json!({}), "{snap}");
    }
    for (w, k) in [(&a, KEY_A), (&b, KEY_B)] {
        let (s, v) = t
            .admin_json(
                "PUT",
                &format!("/admin/api/gateways/mgmt/keys/{}", w.id),
                Some(json!({"token": k})),
            )
            .await;
        assert_eq!(s, 200, "{v}");
    }
    // the workspace is told to refresh
    assert!(t
        .inbox(&a)
        .await
        .iter()
        .any(|m| m["type"] == "refresh-hint"));

    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    let g = &snap["credentials"]["gateway-mgmt"];
    assert_eq!(
        g,
        &json!({"kind": "anthropic", "url": "https://ai.example.com", "token": KEY_A,
            "models": {"opus": "claude-opus", "sonnet": "claude-sonnet"}, "headers": {"x-team": "orch-dev"}})
    );
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["credentials"]["gateway-mgmt"]["token"], KEY_B);
    assert!(
        !snap.to_string().contains(KEY_A),
        "Home must never see Pilatus's key"
    );
    let (_, snap) = t.call(&c, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["credentials"], json!({}));

    // a change without `headers` (the admin page) keeps them
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/gateways/mgmt",
            Some(json!({"kind": "anthropic", "url": "https://ai.example.com",
                "models": {"opus": "claude-opus", "sonnet": "claude-sonnet"}})),
        )
        .await;
    assert_eq!(s, 200);
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    assert_eq!(
        snap["credentials"]["gateway-mgmt"]["headers"],
        json!({"x-team": "orch-dev"})
    );

    // the admin list: address, kind, header names and who has a key; never a key or a header value
    let (s, list) = t.admin_json("GET", "/admin/api/gateways", None).await;
    assert_eq!(s, 200);
    let text = list.to_string();
    assert!(
        !text.contains(KEY_A) && !text.contains(KEY_B) && !text.contains("orch-dev"),
        "{text}"
    );
    let it = &list["items"][0];
    assert_eq!(it["name"], "mgmt");
    assert_eq!(it["credential"], "gateway-mgmt");
    assert_eq!(it["url"], "https://ai.example.com");
    assert_eq!(it["headers"], json!(["x-team"]));
    let mut have: Vec<String> = it["keys"]
        .as_array()
        .unwrap()
        .iter()
        .map(|k| k["ws"].as_str().unwrap().to_string())
        .collect();
    have.sort();
    let mut want = vec![a.id.clone(), b.id.clone()];
    want.sort();
    assert_eq!(have, want);

    // revoke Home: its next refresh has no gateway, Pilatus keeps its own
    let (s, _) = t
        .admin_json(
            "DELETE",
            &format!("/admin/api/gateways/mgmt/keys/{}", b.id),
            None,
        )
        .await;
    assert_eq!(s, 204);
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["credentials"], json!({}));
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["credentials"]["gateway-mgmt"]["token"], KEY_A);
    let (s, _) = t
        .admin_json(
            "DELETE",
            &format!("/admin/api/gateways/mgmt/keys/{}", b.id),
            None,
        )
        .await;
    assert_eq!(s, 404);

    // the whole gateway goes: every key with it
    let (s, _) = t
        .admin_json("DELETE", "/admin/api/gateways/mgmt", None)
        .await;
    assert_eq!(s, 204);
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["credentials"], json!({}));
    let n: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM gateway_keys", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, 0);

    // every set and revoke is in the relay's history, never a key
    let (_, hist) = t.admin_json("GET", "/admin/api/history", None).await;
    let h = hist.to_string();
    assert!(h.contains("Model gateway mgmt added"), "{h}");
    assert!(
        h.contains("key given for Pilatus") && h.contains("key taken back from Home"),
        "{h}"
    );
    assert!(h.contains("Model gateway mgmt removed"), "{h}");
    assert!(!h.contains(KEY_A) && !h.contains(KEY_B));
}

#[tokio::test]
async fn keys_are_sealed_per_gateway_and_workspace() {
    let t = start().await;
    let (a, b) = (t.add_ws("Pilatus").await, t.add_ws("Home").await);
    add_gateway(&t).await;
    t.admin_json(
        "PUT",
        &format!("/admin/api/gateways/mgmt/keys/{}", a.id),
        Some(json!({"token": KEY_A})),
    )
    .await;
    {
        let db = t.app.db.lock().unwrap();
        let blob: Vec<u8> = db
            .query_row("SELECT token FROM gateway_keys WHERE ws=?1", [&a.id], |r| {
                r.get(0)
            })
            .unwrap();
        assert!(
            !String::from_utf8_lossy(&blob).contains(KEY_A),
            "the key is sealed at rest"
        );
        let head: Vec<u8> = db
            .query_row("SELECT headers FROM gateways", [], |r| r.get(0))
            .unwrap();
        assert!(
            !String::from_utf8_lossy(&head).contains("orch-dev"),
            "the headers are sealed at rest"
        );
        // Pilatus's sealed key copied to Home's row does not open there: nothing goes out
        db.execute(
            "INSERT INTO gateway_keys(name,ws,token,set_at) VALUES('mgmt',?1,?2,0)",
            rusqlite::params![b.id, blob],
        )
        .unwrap();
    }
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["credentials"], json!({}), "{snap}");
}

#[tokio::test]
async fn refuses_bad_addresses_sign_in_headers_and_unknown_targets() {
    let t = start().await;
    let a = t.add_ws("Pilatus").await;
    for url in [
        "http://ai.example.com",
        "https://127.0.0.1",
        "https://localhost",
        "https://10.1.2.3",
        "https://169.254.169.254",
        "https://[fe80::1]",
        "https://u:p@ai.example.com",
        "https://ai.example.com/?k=1",
    ] {
        let (s, v) = t
            .admin_json(
                "PUT",
                "/admin/api/gateways/g1",
                Some(json!({"url": url, "models": {"opus": "m"}})),
            )
            .await;
        assert_eq!(s, 422, "{url}: {v}");
    }
    for h in ["Authorization", "x-api-key", "api-key"] {
        let (s, _) = t
            .admin_json("PUT", "/admin/api/gateways/g1",
                Some(json!({"url": "https://ai.example.com", "models": {"opus": "m"}, "headers": {h: "Bearer x"}})))
            .await;
        assert_eq!(s, 422, "{h}");
    }
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/gateways/-bad",
            Some(json!({"url": "https://ai.example.com", "models": {"opus": "m"}})),
        )
        .await;
    assert_eq!(s, 422);
    // a key for a gateway or a workspace that is not there
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/gateways/none/keys/{}", a.id),
            Some(json!({"token": "k"})),
        )
        .await;
    assert_eq!(s, 404);
    add_gateway(&t).await;
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/gateways/mgmt/keys/ws_nope",
            Some(json!({"token": "k"})),
        )
        .await;
    assert_eq!(s, 404);
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/gateways/mgmt/keys/{}", a.id),
            Some(json!({"token": ""})),
        )
        .await;
    assert_eq!(s, 422);
    // a plain shared secret may not take a gateway's name
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/shared/credentials/gateway-mgmt",
            Some(json!({"value": "x"})),
        )
        .await;
    assert_eq!(s, 422);
    // no admin token: nothing
    let r = t
        .http
        .get(format!("{}/admin/api/gateways", t.admin))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
}

#[tokio::test]
async fn a_removed_workspace_takes_its_key_with_it() {
    let t = start().await;
    let a = t.add_ws("Pilatus").await;
    add_gateway(&t).await;
    t.admin_json(
        "PUT",
        &format!("/admin/api/gateways/mgmt/keys/{}", a.id),
        Some(json!({"token": KEY_A})),
    )
    .await;
    let (s, v) = t
        .admin_json("DELETE", &format!("/admin/api/workspaces/{}", a.id), None)
        .await;
    assert!(s == 200 || s == 204, "{s} {v}");
    let n: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM gateway_keys", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, 0);
}
