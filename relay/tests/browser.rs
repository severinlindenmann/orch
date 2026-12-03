// Browser sign-in (ORCH-1197): a browser is a device like a phone, made on the relay admin page with kind "browser".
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

async fn sign_in_browser(t: &T, ws: &Ws) -> (String, String) {
    let (s, v) = add_device(t, ws, json!({"name": "Max laptop", "kind": "browser"})).await;
    assert_eq!(s, 201, "{v}");
    let r = pair_with(
        t,
        &code_of(v["link"].as_str().unwrap()),
        Some("https://relay.test"),
    )
    .await;
    assert_eq!(r.status(), 201);
    let pv: Value = r.json().await.unwrap();
    (
        pv["phone_id"].as_str().unwrap().to_string(),
        pv["token"].as_str().unwrap().to_string(),
    )
}

#[tokio::test]
async fn browser_invitation_links_to_the_relay_page_with_the_code_after_the_hash() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let (s, v) = add_device(&t, &a, json!({"name": "Max laptop", "kind": "browser"})).await;
    assert_eq!(s, 201, "{v}");
    let link = v["link"].as_str().unwrap();
    // The code sits after `#`: browsers never send it to a server, so it stays out of every request log.
    assert!(
        link.starts_with("https://relay.test/app#code=pc_"),
        "{link}"
    );
    assert!(v["phone_id"].as_str().unwrap().starts_with("ph_"));
    assert_eq!(v["kind"], "browser");
    // A phone keeps the app link.
    let (_, p) = add_device(&t, &a, json!({"name": "P"})).await;
    assert!(p["link"].as_str().unwrap().starts_with("orch://pair?"));
    assert_eq!(p["kind"], "phone");
    // Unknown kinds are refused plainly.
    let (s, e) = add_device(&t, &a, json!({"name": "X", "kind": "tablet"})).await;
    assert_eq!(s, 422, "{e}");
}

#[tokio::test]
async fn browser_signs_in_once_and_is_listed_with_its_kind() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let (s, v) = add_device(&t, &a, json!({"name": "Max laptop", "kind": "browser"})).await;
    assert_eq!(s, 201);
    let code = code_of(v["link"].as_str().unwrap());
    assert_eq!(
        pair_with(&t, &code, Some("https://relay.test"))
            .await
            .status(),
        201
    );
    assert_eq!(
        pair_with(&t, &code, Some("https://relay.test"))
            .await
            .status(),
        410,
        "one use only"
    );
    // The admin list and the workspace snapshot say it is a browser; the name stays the admin's.
    let (_, l) = t.admin_json("GET", "/admin/api/phones", None).await;
    assert_eq!(l["items"][0]["kind"], "browser");
    assert_eq!(l["items"][0]["paired"], true);
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    let devs = snap["workspaces"]["phones"].as_array().unwrap();
    assert_eq!(devs.len(), 1, "{snap}");
    assert_eq!(devs[0]["kind"], "browser");
    assert_eq!(devs[0]["name"], "Max laptop");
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
    let (_, v) = add_device(&t, &a, json!({"name": "Max laptop", "kind": "browser"})).await;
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
async fn a_browser_invitation_cannot_be_merged_into_a_phone_and_back() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let phone = t.pair_phone(&[&a]).await;
    let (_, v) = add_device(&t, &b, json!({"name": "Max laptop", "kind": "browser"})).await;
    let code = code_of(v["link"].as_str().unwrap());
    let (s, e) = t
        .phone(
            &phone,
            "POST",
            "/v1/phone/invitations/redeem",
            Some(json!({"code": code})),
        )
        .await;
    assert_eq!(s, 410, "a phone does not take a browser's invitation: {e}");
    let (_, w) = t.phone(&phone, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(
        w["items"].as_array().unwrap().len(),
        1,
        "the phone gained nothing"
    );
    // The refused invitation still works for a browser that is already signed in (browser to browser).
    let br0 = sign_in_browser(&t, &a).await;
    let (s, r) = t
        .phone(
            &br0,
            "POST",
            "/v1/phone/invitations/redeem",
            Some(json!({"code": code})),
        )
        .await;
    assert_eq!(s, 200, "{r}");
    assert_eq!(r["workspaces"], json!([{"id": b.id, "name": "B"}]));
    // A browser does not take a phone's invitation either.
    let br = sign_in_browser(&t, &a).await;
    let (_, p) = add_device(&t, &b, json!({"name": "P2"})).await;
    let pcode = code_of(p["link"].as_str().unwrap());
    let (s, _) = t
        .phone(
            &br,
            "POST",
            "/v1/phone/invitations/redeem",
            Some(json!({"code": pcode})),
        )
        .await;
    assert_eq!(s, 410);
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
async fn pair_answer_names_the_browser_by_the_admin_label() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, v) = add_device(&t, &a, json!({"name": "Max laptop", "kind": "browser"})).await;
    let r = pair_with(
        &t,
        &code_of(v["link"].as_str().unwrap()),
        Some("https://relay.test"),
    )
    .await;
    assert_eq!(r.status(), 201);
    let pv: Value = r.json().await.unwrap();
    // The page shows this name ("Signed in as Max laptop"); the browser's own name was ignored.
    assert_eq!(pv["name"], "Max laptop");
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
            // The code is read from after `#` and sent only by the Sign in press (a POST).
            assert!(body.contains("location.hash") && body.contains("/v1/phone/pair"));
            assert!(body.contains("function icon") || body.contains("window.icon"));
        }
    }
}

#[tokio::test]
async fn an_expired_browser_invitation_lets_nobody_in() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, v) = add_device(&t, &a, json!({"name": "Max laptop", "kind": "browser"})).await;
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE pair_codes SET expires_at=1", [])
        .unwrap();
    let r = pair_with(
        &t,
        &code_of(v["link"].as_str().unwrap()),
        Some("https://relay.test"),
    )
    .await;
    assert!(
        [401, 404, 410].contains(&r.status().as_u16()),
        "{}",
        r.status()
    );
    let (_, list) = t.admin_json("GET", "/admin/api/phones", None).await;
    assert!(list["items"]
        .as_array()
        .unwrap()
        .iter()
        .all(|p| p["paired"] == false));
}

#[tokio::test]
async fn two_browsers_racing_on_one_invitation_sign_in_only_one() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, v) = add_device(&t, &a, json!({"name": "Max laptop", "kind": "browser"})).await;
    let code = code_of(v["link"].as_str().unwrap());
    let (r1, r2) = tokio::join!(
        pair_with(&t, &code, Some("https://relay.test")),
        pair_with(&t, &code, Some("https://relay.test"))
    );
    let mut s = [r1.status().as_u16(), r2.status().as_u16()];
    s.sort();
    assert_eq!(s[0], 201, "{s:?}");
    assert_ne!(
        s[1], 201,
        "the same invitation signed in two browsers: {s:?}"
    );
}

/// ORCH-2832 (message-standard.md §12, D4): the page reads the one feed and its live stream, makes its own key that
/// never leaves the browser, and a browser paired with that key answers a request: the relay settles it at once with
/// `where: browser` and hands the state back on the browser's own feed.
#[tokio::test]
async fn the_browser_page_reads_the_feed_and_answers_with_its_own_key() {
    use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
    use ed25519_dalek::{Signer, SigningKey};
    let t = start().await;
    let js = t
        .http
        .get(format!("{}/app/app.js", t.base))
        .send()
        .await
        .unwrap()
        .text()
        .await
        .unwrap();
    for needle in [
        "'/v1/feed?limit=200'",
        "fetch('/v1/feed/live'",
        "h['Last-Event-ID'] = F.cursor",
        "'/v1/feed/messages'",
        "generateKey({ name: 'Ed25519' }, false, ['sign', 'verify'])",
        "pair.public_key = key.pub",
    ] {
        assert!(js.contains(needle), "app.js lacks {needle}");
    }
    assert!(!js.contains("exportKey('pkcs8'") && !js.contains("exportKey('jwk', kp.privateKey"));

    let a = t.add_ws("Orch Dev").await;
    let (s, v) = add_device(&t, &a, json!({"name": "Max laptop", "kind": "browser"})).await;
    assert_eq!(s, 201, "{v}");
    let sk = SigningKey::from_bytes(&[7; 32]);
    let r = t
        .http
        .post(format!("{}/v1/phone/pair", t.base))
        .json(
            &json!({"code": code_of(v["link"].as_str().unwrap()), "name": "Browser",
            "public_key": URL_SAFE_NO_PAD.encode(sk.verifying_key().to_bytes())}),
        )
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 201);
    let pv: Value = r.json().await.unwrap();
    let dev = (
        pv["phone_id"].as_str().unwrap().to_string(),
        pv["token"].as_str().unwrap().to_string(),
    );
    let req = json!({"schema": "orch.msg/2", "id": mid(), "from": a.id, "to": "person", "chat": "c_secondserver0001",
        "created_at": "2026-12-02T09:00:00Z", "seq": 1, "kind": "request", "subtype": "question",
        "summary": "Plan ready. Start work?", "request": {"options": [{"id": "start", "label": "Start work"},
        {"id": "change", "label": "Change"}], "respondents": ["human:owner"]}});
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(req.clone())).await;
    assert_eq!(s, 201, "{v}");
    let ans = json!({"schema": "orch.msg/2", "id": mid(), "from": dev.0, "to": a.id, "chat": "c_secondserver0001",
        "created_at": "2026-12-02T09:01:00Z", "kind": "message", "subtype": "answer", "reply_to": req["id"],
        "summary": "Start work", "answer": {"option": "start", "label": "Start work",
        "client_id": "88888888-8888-4888-8888-888888888888"}});
    // the bytes the page signs: the message as JSON, purpose msg (msgsig.md)
    let signed = serde_json::to_vec(&ans).unwrap();
    let sig = sk.sign(&orch_relay::msgsig::signature_input("msg", &signed));
    let mut body = ans.clone();
    body["envelope"] = json!({"sig_v": 1, "key_id": orch_relay::msgsig::key_id(&sk.verifying_key().to_bytes()),
        "signed": URL_SAFE_NO_PAD.encode(&signed), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())});
    let (s, v) = t.phone(&dev, "POST", "/v1/feed/messages", Some(body)).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(
        (
            v["settled"]["value"].as_str(),
            v["settled"]["where"].as_str()
        ),
        (Some("answered"), Some("browser"))
    );
    let (s, f) = t.phone(&dev, "GET", "/v1/feed", None).await;
    assert_eq!(s, 200, "{f}");
    let st = f["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| &i["message"])
        .find(|m| m["kind"] == "state" && m["state"]["of"] == req["id"])
        .expect("the relay's state is on the browser's own feed");
    assert_eq!(st["relay"]["settled"], true);
    assert_eq!(st["state"]["by"], format!("human:{}", dev.0));
}
