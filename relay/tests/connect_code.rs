//! One-time connect codes (ORCH-4461, relay-api.md "One-time connect code"), and more than one dashboard address.
mod common;
use common::*;
use serde_json::{json, Value};

fn key(c: char) -> String {
    format!("orn_{}", c.to_string().repeat(43))
}

fn pk(i: usize) -> Value {
    let v: Value =
        serde_json::from_str(include_str!("../../contracts/vectors/signing-key-v1.json")).unwrap();
    json!({"alg": "ed25519", "public_key": v["good"][i]["public_key"]})
}

async fn make(t: &T, id: &str, body: Value) -> (u16, Value) {
    t.admin_json(
        "POST",
        &format!("/admin/api/workspaces/{id}/connect-code"),
        Some(body),
    )
    .await
}

async fn redeem(t: &T, code: &str, token: &str) -> (u16, Value) {
    let r = t
        .http
        .post(format!("{}/v1/connect", t.base))
        .json(&json!({"code": code, "token": token}))
        .send()
        .await
        .unwrap();
    let s = r.status().as_u16();
    if s == 200 {
        assert_eq!(r.headers()["cache-control"], "no-store");
    }
    (s, r.json().await.unwrap_or(Value::Null))
}

#[tokio::test]
async fn a_new_workspace_joins_with_its_own_keys() {
    let t = start().await;
    let a = t.add_ws("Remote").await;
    let (s, v) = make(&t, &a.id, json!({})).await;
    assert_eq!(s, 201, "{v}");
    let code = v["code"].as_str().unwrap().to_string();
    assert!(code.starts_with("orcc_"));
    assert_eq!(v["name"], "Remote");
    let stored: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT COUNT(*) FROM connect_codes WHERE hash=?1",
            [&code],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(stored, 0, "only the hash is kept");

    let (s, v) = redeem(&t, &code, &key('A')).await;
    assert_eq!((s, v["workspace"].as_str()), (200, Some(a.id.as_str())));
    assert!(
        v.get("token").is_none(),
        "no secret comes back in the answer"
    );
    // the answer was lost: the same machine asks again and nothing changes
    assert_eq!(redeem(&t, &code, &key('A')).await.0, 200);
    // somebody else with the same code: refused, and the first machine stays connected
    assert_eq!(redeem(&t, &code, &key('B')).await.0, 410);
    let me = Ws {
        id: a.id.clone(),
        token: key('A'),
    };
    assert_eq!(
        t.call(&me, "PUT", "/v1/me/signing-key", Some(pk(0)))
            .await
            .0,
        201
    );
    // a repeated call after the key was registered does not drop it
    assert_eq!(redeem(&t, &code, &key('A')).await.0, 200);
    let (_, w) = t.call(&me, "GET", "/v1/whoami", None).await;
    assert_eq!(w["signing_key"]["public_key"], pk(0)["public_key"]);

    let (_, hist) = t.admin_json("GET", "/admin/api/history", None).await;
    let text = hist.to_string();
    assert!(text.contains("a one-time connect code was made"));
    assert!(text.contains("connected with a one-time code from 127.0.0.1"));
    assert!(!text.contains(&code));
}

#[tokio::test]
async fn moving_a_connected_workspace_is_said_and_ends_the_old_machine() {
    let t = start().await;
    let a = t.add_ws("Moves").await;
    assert_eq!(
        t.call(&a, "PUT", "/v1/me/signing-key", Some(pk(0))).await.0,
        201
    );
    let (s, v) = make(&t, &a.id, json!({})).await;
    assert_eq!(s, 409, "{v}");
    assert!(v["message"].as_str().unwrap().contains("disconnected"));
    assert_eq!(make(&t, &a.id, json!({"move": "yes"})).await.0, 422);
    let (s, v) = make(&t, &a.id, json!({"move": true})).await;
    assert_eq!(s, 201, "{v}");
    // nothing changes until the code is used
    assert_eq!(t.call(&a, "GET", "/v1/whoami", None).await.0, 200);
    let code = v["code"].as_str().unwrap();
    assert_eq!(redeem(&t, code, &key('C')).await.0, 200);
    assert_eq!(t.call(&a, "GET", "/v1/whoami", None).await.0, 401);
    let new = Ws {
        id: a.id.clone(),
        token: key('C'),
    };
    // no copied key: the new machine registers its own
    let (s, v) = t.call(&new, "PUT", "/v1/me/signing-key", Some(pk(1))).await;
    assert_eq!(s, 201, "{v}");
}

#[tokio::test]
async fn a_code_never_takes_over_a_workspace_that_connected_meanwhile() {
    let t = start().await;
    let a = t.add_ws("Raced").await;
    let (_, v) = make(&t, &a.id, json!({})).await;
    // the access key the admin handed out is used first
    assert_eq!(t.call(&a, "GET", "/v1/whoami", None).await.0, 200);
    assert_eq!(
        redeem(&t, v["code"].as_str().unwrap(), &key('A')).await.0,
        410
    );
    assert_eq!(t.call(&a, "GET", "/v1/whoami", None).await.0, 200);
}

#[tokio::test]
async fn a_code_ends() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let path = format!("/admin/api/workspaces/{}", a.id);
    let code = |v: Value| v["code"].as_str().unwrap().to_string();
    // a newer code replaces it
    let first = code(make(&t, &a.id, json!({})).await.1);
    let second = code(make(&t, &a.id, json!({})).await.1);
    assert_eq!(redeem(&t, &first, &key('A')).await.0, 410);
    // Replace access key ends it
    assert_eq!(
        t.admin_json("POST", &format!("{path}/token"), None).await.0,
        200
    );
    assert_eq!(redeem(&t, &second, &key('A')).await.0, 410);
    // time ends it
    let third = code(make(&t, &a.id, json!({})).await.1);
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE connect_codes SET expires_at=1", [])
        .unwrap();
    assert_eq!(redeem(&t, &third, &key('A')).await.0, 410);
    // so does deleting the workspace
    let fourth = code(make(&t, &a.id, json!({})).await.1);
    assert_eq!(t.admin_json("DELETE", &path, None).await.0, 204);
    assert_eq!(redeem(&t, &fourth, &key('A')).await.0, 410);
    assert_eq!(make(&t, &a.id, json!({})).await.0, 404);
}

#[tokio::test]
async fn bad_calls_change_nothing() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, v) = make(&t, &a.id, json!({})).await;
    let code = v["code"].as_str().unwrap();
    for bad in ["", "orn_short", &key('A')[..46], &format!("{}=", key('A'))] {
        assert_eq!(redeem(&t, code, bad).await.0, 422, "{bad}");
    }
    assert_eq!(redeem(&t, "pc_x", &key('A')).await.0, 422);
    assert_eq!(redeem(&t, "orcc_unknown", &key('A')).await.0, 410);
    let r = t
        .http
        .post(format!(
            "{}/admin/api/workspaces/{}/connect-code",
            t.admin, a.id
        ))
        .json(&json!({}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401, "only the admin makes a code");
    let r = t
        .http
        .post(format!(
            "{}/admin/api/workspaces/{}/connect-code",
            t.base, a.id
        ))
        .header("X-Orch-Admin", ADMIN)
        .json(&json!({}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 404, "never on the public address");
    assert_eq!(
        redeem(&t, code, &key('A')).await.0,
        200,
        "the code still works"
    );
}

#[tokio::test]
async fn more_than_one_dashboard_address() {
    let t = start().await;
    let a = t.add_ws("Doors").await;
    let path = format!("/admin/api/workspaces/{}/dashboard", a.id);
    let flow = |origin: &str| {
        Some(
            json!({"state": "s".repeat(22), "nonce": "n".repeat(22), "code_challenge": "c".repeat(43),
            "code_challenge_method": "S256", "return_to": format!("{origin}/signin/relay/back")}),
        )
    };
    let two = json!({"urls": ["https://Work.example.com/", "https://work.example.com:8443",
        "https://work.example.com:443"]});
    let (s, v) = t.admin_json("PUT", &path, Some(two)).await;
    assert_eq!(s, 200, "{v}");
    let want = json!(["https://work.example.com", "https://work.example.com:8443"]);
    assert_eq!(v["dashboard_url"], want[0]);
    assert_eq!(v["dashboard_urls"], want, "written one way, no doubles");
    let (_, l) = t.admin_json("GET", "/admin/api/workspaces", None).await;
    assert_eq!(l["items"][0]["dashboard_urls"], want);
    for ok in ["https://work.example.com", "https://work.example.com:8443"] {
        let (s, v) = t.call(&a, "POST", "/v1/signin/flows", flow(ok)).await;
        assert_eq!(s, 201, "{ok}: {v}");
    }
    for no in [
        "https://work.example.com:9443",
        "http://work.example.com:8443",
        "https://x.work.example.com",
    ] {
        let (s, _) = t.call(&a, "POST", "/v1/signin/flows", flow(no)).await;
        assert_eq!(s, 409, "{no}");
    }
    let many: Vec<String> = (0..6)
        .map(|i| format!("https://d{i}.example.com"))
        .collect();
    for bad in [
        json!({"urls": many}),
        json!({"urls": ["https://ok.example.com", "http://no.example.com"]}),
        json!({"urls": "https://ok.example.com"}),
        json!({"url": "https://ok.example.com", "urls": []}),
    ] {
        assert_eq!(
            t.admin_json("PUT", &path, Some(bad.clone())).await.0,
            422,
            "{bad}"
        );
    }
    // the old form still sets exactly one, and an empty list clears
    let (_, v) = t
        .admin_json(
            "PUT",
            &path,
            Some(json!({"url": "https://one.example.com"})),
        )
        .await;
    assert_eq!(v["dashboard_urls"], json!(["https://one.example.com"]));
    let (_, v) = t.admin_json("PUT", &path, Some(json!({"urls": []}))).await;
    assert_eq!(
        (&v["dashboard_url"], &v["dashboard_urls"]),
        (&Value::Null, &json!([]))
    );
}
