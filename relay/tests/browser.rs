// Old browser links (ORCH-1197): a browser device of kind "browser" with a token. Since ORCH-4140 the admin makes
// no new ones (the web app signs in with the relay account, tests/web_app.rs); the ones there keep working until
// their cut, within the Web app switch.
mod common;
use common::*;
use serde_json::{json, Value};

async fn add_device(t: &T, ws: &Ws, body: Value) -> (u16, Value) {
    let mut b = body;
    b["workspaces"] = json!([ws.id]);
    t.admin_json("POST", "/admin/api/phones", Some(b)).await
}

fn code_of(link: &str) -> String {
    link.rsplit("code=").next().unwrap().to_string()
}

async fn pair_with(t: &T, code: &str, origin: Option<&str>) -> reqwest::Response {
    let mut r = t
        .http
        .post(format!("{}/v1/phone/pair", t.base))
        .json(&json!({"code": code, "name": "Firefox"}));
    if let Some(o) = origin {
        r = r.header("Origin", o);
    }
    r.send().await.unwrap()
}

/// An old browser link as the relay has it from before ORCH-4140, with the Web app on for its workspace.
async fn sign_in_browser(t: &T, ws: &Ws) -> (String, String) {
    let id = orch_relay::util::rand_id("ph_", 10);
    let tok = orch_relay::util::rand_token("orn_", 32);
    let list = json!([ws.id]).to_string();
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "INSERT INTO phones(id,name,workspaces,grant_ws,token_hash,created_at,paired_at,kind) VALUES(?1,'Max laptop',?2,?2,?3,?4,?4,'browser')",
            rusqlite::params![id, list, orch_relay::util::token_hash(&tok), orch_relay::util::now()],
        )
        .unwrap();
    let (s, v) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/web-app", ws.id),
            Some(json!({"on": true})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    (id, tok)
}

#[tokio::test]
async fn phone_snapshot_says_phone() {
    let t = start().await;
    let a = t.add_ws("A").await;
    t.pair_phone(&[&a]).await;
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["workspaces"]["phones"][0]["kind"], "phone");
}

#[tokio::test]
async fn browser_uses_the_device_api_and_its_text_comes_from_its_own_id() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let b = sign_in_browser(&t, &a).await;
    let (s, w) = t.phone(&b, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(s, 200, "{w}");
    assert_eq!(w["items"][0]["id"], json!(a.id));
    let (s, v) = t
        .phone(
            &b,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": a.id, "text": "hello from the browser"})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let got = t.inbox(&a).await;
    let m = got
        .iter()
        .find(|m| m["type"] == "text")
        .expect("text arrived");
    assert_eq!(
        m["from"],
        json!(b.0),
        "from is set by the relay from the device token"
    );
}

#[tokio::test]
async fn requests_from_another_web_origin_are_refused() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, v) = add_device(&t, &a, json!({"name": "Max phone"})).await;
    let code = code_of(v["link"].as_str().unwrap());
    // A page on another site cannot use up or redeem the invitation...
    assert_eq!(
        pair_with(&t, &code, Some("https://evil.example"))
            .await
            .status(),
        403
    );
    assert_eq!(pair_with(&t, &code, Some("null")).await.status(), 403);
    // ...so it still works from the relay's own page.
    let r = pair_with(&t, &code, Some("https://relay.test")).await;
    assert_eq!(r.status(), 201);
    let pv: Value = r.json().await.unwrap();
    let (id, tok) = (
        pv["phone_id"].as_str().unwrap(),
        pv["token"].as_str().unwrap(),
    );
    // ...and a signed-in device's token is refused when sent from another site.
    let r = t
        .http
        .get(format!("{}/v1/phone/workspaces", t.base))
        .header("X-Orch-Phone", id)
        .header("Authorization", format!("Bearer {tok}"))
        .header("Origin", "https://evil.example")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 403);
    // The phone app sends no Origin and keeps working.
    let (s, _) = t
        .phone(
            &(id.to_string(), tok.to_string()),
            "GET",
            "/v1/phone/workspaces",
            None,
        )
        .await;
    assert_eq!(s, 200);
}

#[tokio::test]
async fn device_api_sends_no_cross_site_permission() {
    let t = start().await;
    let r = t
        .http
        .request(
            reqwest::Method::OPTIONS,
            format!("{}/v1/phone/workspaces", t.base),
        )
        .header("Origin", "https://evil.example")
        .header("Access-Control-Request-Method", "GET")
        .send()
        .await
        .unwrap();
    assert!(r.headers().get("access-control-allow-origin").is_none());
}

#[tokio::test]
async fn cut_browser_is_refused_from_its_next_request() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let b = sign_in_browser(&t, &a).await;
    let (s, _) = t
        .admin_json("DELETE", &format!("/admin/api/phones/{}", b.0), None)
        .await;
    assert_eq!(s, 204);
    let (s, _) = t.phone(&b, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(s, 401);
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["workspaces"]["phones"], json!([]));
}

#[test]
fn a_database_from_before_browsers_gets_kind_phone_and_keeps_working() {
    let dir = tempfile::tempdir().unwrap();
    let c = rusqlite::Connection::open(dir.path().join("relay.db")).unwrap();
    // The phones table exactly as it was before this change, with a paired phone and an open invitation.
    c.execute_batch(
        "CREATE TABLE phones(id TEXT PRIMARY KEY, name TEXT NOT NULL, workspaces TEXT NOT NULL,
            token_hash TEXT, apns_token TEXT, sandbox INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
            last_seen INTEGER, paired_at INTEGER);
         INSERT INTO phones(id,name,workspaces,token_hash,created_at) VALUES('ph_aaaaaaaaaa','Old','[]','h',1);
         INSERT INTO phones(id,name,workspaces,created_at) VALUES('ph_bbbbbbbbbb','Invited','[]',2);",
    )
    .unwrap();
    for _ in 0..2 {
        orch_relay::store::init(&c).unwrap();
    }
    let kinds: Vec<(String, String, Option<String>)> = c
        .prepare("SELECT id,kind,token_hash FROM phones ORDER BY id")
        .unwrap()
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap();
    assert_eq!(
        kinds,
        vec![
            ("ph_aaaaaaaaaa".into(), "phone".into(), Some("h".into())),
            ("ph_bbbbbbbbbb".into(), "phone".into(), None),
        ]
    );
}

#[tokio::test]
async fn relay_serves_the_browser_page_with_strict_headers() {
    let t = start().await;
    for (path, ct) in [
        ("/app", "text/html"),
        ("/app/app.css", "text/css"),
        ("/app/app.js", "text/javascript"),
    ] {
        let r = t
            .http
            .get(format!("{}{path}", t.base))
            .send()
            .await
            .unwrap();
        assert_eq!(r.status(), 200, "{path}");
        let h = r.headers().clone();
        let get = |k: &str| {
            h.get(k)
                .map(|v| v.to_str().unwrap().to_string())
                .unwrap_or_default()
        };
        assert!(get("content-type").starts_with(ct), "{path}");
        let csp = get("content-security-policy");
        // Only the relay's own scripts run; no inline script, no framing, no other site to talk to.
        assert!(csp.contains("script-src 'self'"), "{csp}");
        assert!(
            !csp.contains("unsafe-inline") && !csp.contains("unsafe-eval"),
            "{csp}"
        );
        assert!(csp.contains("frame-ancestors 'none'"), "{csp}");
        assert!(csp.contains("connect-src 'self'"), "{csp}");
        assert_eq!(get("x-frame-options"), "DENY");
        assert_eq!(get("referrer-policy"), "no-referrer");
        assert_eq!(get("x-content-type-options"), "nosniff");
        // Never CORS: no other site may read the page or an answer of the device API.
        assert!(h.get("access-control-allow-origin").is_none(), "{path}");
        let body = r.text().await.unwrap();
        if path == "/app" {
            // No inline script and no style attribute (both blocked by the rules above).
            assert!(
                !body.contains("<script>") && !body.contains(" style="),
                "inline code in the page"
            );
            assert!(body.contains("src=\"/app/app.js\""));
        }
        if path == "/app/app.js" {
            // ORCH-4140: the sign-in is the relay account's (PKCE, finished by a same-origin POST); every write
            // carries X-Orch-App and a proof of the browser's key, and the key never leaves the browser.
            assert!(body.contains("/app/signin/start") && body.contains("/app/signin/finish"));
            assert!(body.contains("X-Orch-App") && body.contains("X-Orch-Proof"));
            assert!(!body.contains("/v1/phone/pair") && !body.contains("exportKey('pkcs8'"));
            assert!(body.contains("function icon") || body.contains("window.icon"));
        }
    }
}
