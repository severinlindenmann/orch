//! The answer of an MCP sign-in through the relay (ORCH-4621, contracts/mcp-return.md section 6).
mod common;
use common::*;
use reqwest::{Method, Response};
use serde_json::{json, Value};

fn answers() -> Value {
    let v: Value =
        serde_json::from_str(include_str!("../../contracts/vectors/mcp-return-v1.json")).unwrap();
    v["answers"].clone()
}

struct Case {
    t: T,
    a: Ws,
    server: String,
    state: String,
    hash: String,
}

async fn case() -> Case {
    let v = answers();
    let s = |k: &str| v[k].as_str().unwrap().to_string();
    let t = start().await;
    let a = t.add_ws("A").await;
    Case {
        t,
        a,
        server: s("server"),
        state: s("state"),
        hash: s("state_hash"),
    }
}

impl Case {
    async fn wait_for(&self, w: &Ws, hash: &str) -> u16 {
        let body = json!({"state_hash": hash, "server": self.server});
        self.t
            .call(w, "POST", "/v1/mcp/returns", Some(body))
            .await
            .0
    }

    async fn browser(&self, method: Method, ws: &str, server: &str, query: &str) -> Response {
        let c = reqwest::Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .unwrap();
        c.request(
            method,
            format!("{}/mcp/return/{ws}/{server}?{query}", self.t.base),
        )
        .send()
        .await
        .unwrap()
    }

    async fn fetch(&self, w: &Ws, wait: u8) -> (u16, Value) {
        let path = format!("/v1/mcp/returns/{}?wait={wait}", self.hash);
        self.t.call(w, "GET", &path, None).await
    }
}

#[tokio::test]
async fn every_answer_of_the_contract_reaches_the_waiting_workspace_once() {
    let c = case().await;
    for q in answers()["taken"].as_array().unwrap() {
        let q = q.as_str().unwrap();
        assert_eq!(c.wait_for(&c.a, &c.hash).await, 201);
        assert_eq!(c.fetch(&c.a, 0).await.0, 204);
        let r = c.browser(Method::GET, &c.a.id, &c.server, q).await;
        assert_eq!(r.status(), 200, "{q}");
        // a second answer never replaces the first
        let again = format!("code=evil&state={}", c.state);
        let r = c.browser(Method::GET, &c.a.id, &c.server, &again).await;
        assert_eq!(r.status(), 410);
        // the reply can get lost: the same answer again, until the workspace drops it
        assert_eq!(c.fetch(&c.a, 0).await, (200, json!({ "query": q })));
        assert_eq!(c.fetch(&c.a, 0).await, (200, json!({ "query": q })));
        let path = format!("/v1/mcp/returns/{}", c.hash);
        assert_eq!(c.t.call(&c.a, "DELETE", &path, None).await.0, 204);
        assert_eq!(c.fetch(&c.a, 0).await.0, 404);
        let r = c.browser(Method::GET, &c.a.id, &c.server, q).await;
        assert_eq!(r.status(), 410, "a replay after the end");
    }
}

#[tokio::test]
async fn anything_else_is_refused_and_uses_nothing_up() {
    let c = case().await;
    let b = c.t.add_ws("B").await;
    assert_eq!(c.wait_for(&c.a, &c.hash).await, 201);
    assert_eq!(c.wait_for(&c.a, &c.hash).await, 409);
    for q in answers()["refused"].as_array().unwrap() {
        let r = c
            .browser(Method::GET, &c.a.id, &c.server, q.as_str().unwrap())
            .await;
        assert_eq!(r.status(), 410, "{q}");
    }
    let good = format!("code=c-1&state={}", c.state);
    let long = format!("{good}&x={}", "a".repeat(8 * 1024));
    let other = "0".repeat(32);
    for (ws, server, q, want) in [
        (&c.a.id, &c.server, &long, 410),
        (&c.a.id, &other, &good, 410), // another sign-in server's address (mix-up)
        (&b.id, &c.server, &good, 410),
        (&"ws_zzzzzzzzzz".to_string(), &c.server, &good, 410), // no word on whether it exists
        (&"ws_odd".to_string(), &c.server, &good, 404),
        (&c.a.id, &"xyz".to_string(), &good, 404),
    ] {
        let r = c.browser(Method::GET, ws, server, q).await;
        assert_eq!(r.status(), want, "{ws} {server}");
    }
    let r = c.browser(Method::HEAD, &c.a.id, &c.server, &good).await;
    assert_eq!(r.status(), 410);
    let r = c.browser(Method::POST, &c.a.id, &c.server, &good).await;
    assert_eq!(r.status(), 405);
    assert_eq!(c.fetch(&c.a, 0).await.0, 204, "still waiting");
    let r = c.browser(Method::GET, &c.a.id, &c.server, &good).await;
    assert_eq!(r.status(), 200);
    // only the workspace that waits gets it
    assert_eq!(c.fetch(&b, 0).await.0, 404);
    let path = format!("/v1/mcp/returns/{}", c.hash);
    assert_eq!(c.t.call(&b, "DELETE", &path, None).await.0, 404);
    let r = c.t.http.get(format!("{}{path}", c.t.base)).send().await;
    assert_eq!(r.unwrap().status(), 401);
    assert_eq!(c.fetch(&c.a, 0).await.0, 200);
}

#[tokio::test]
async fn the_page_shows_nothing_of_the_address_and_loads_nothing() {
    let c = case().await;
    c.wait_for(&c.a, &c.hash).await;
    let q = format!(
        "code=SECRETCODE&state={}&error_description=%3Cscript%3EEVIL",
        c.state
    );
    for want in [200, 410] {
        let r = c.browser(Method::GET, &c.a.id, &c.server, &q).await;
        assert_eq!(r.status(), want);
        let h = |k: &str| r.headers()[k].to_str().unwrap().to_string();
        assert_eq!(h("referrer-policy"), "no-referrer");
        assert_eq!(h("cache-control"), "no-store");
        assert_eq!(h("x-content-type-options"), "nosniff");
        let csp = h("content-security-policy");
        assert!(csp.contains("default-src 'none'") && csp.contains("style-src 'sha256-"));
        assert!(!csp.contains("unsafe") && r.headers().get("set-cookie").is_none());
        let page = r.text().await.unwrap();
        assert!(page.contains("orch") && !page.contains("isn’t available"));
        for bad in ["SECRETCODE", "EVIL", "<script", c.state.as_str(), " style="] {
            assert!(!page.contains(bad), "{bad}");
        }
        assert!(page.contains(if want == 200 {
            "<h1>Go back to orch</h1>"
        } else {
            "<h1>This sign-in is not waiting any more</h1>"
        }));
    }
}

#[tokio::test]
async fn a_waiting_fetch_ends_with_the_answer_and_nothing_is_kept_on_disk() {
    let c = case().await;
    c.wait_for(&c.a, &c.hash).await;
    let q = format!("code=SECRETCODE&state={}", c.state);
    let began = std::time::Instant::now();
    let (got, _) = tokio::join!(c.fetch(&c.a, 20), async {
        tokio::time::sleep(std::time::Duration::from_millis(200)).await;
        c.browser(Method::GET, &c.a.id, &c.server, &q).await
    });
    assert_eq!(got, (200, json!({ "query": q })));
    assert!(began.elapsed().as_secs() < 10);
    assert!(c.t.inbox(&c.a).await.is_empty());
    for f in std::fs::read_dir(c.t.dir.path()).unwrap().flatten() {
        if f.path().is_file() {
            let raw = std::fs::read(f.path()).unwrap();
            for word in ["SECRETCODE", c.state.as_str(), c.hash.as_str()] {
                assert!(
                    !raw.windows(word.len()).any(|w| w == word.as_bytes()),
                    "{word} in {:?}",
                    f.path()
                );
            }
        }
    }
}

#[tokio::test]
async fn a_workspace_waits_for_twenty_at_most_and_odd_values_are_refused() {
    let c = case().await;
    for i in 0..20 {
        assert_eq!(c.wait_for(&c.a, &format!("{i:064x}")).await, 201);
    }
    assert_eq!(c.wait_for(&c.a, &c.hash).await, 429);
    let b = c.t.add_ws("B").await;
    assert_eq!(c.wait_for(&b, &c.hash).await, 201);
    assert_eq!(c.wait_for(&b, "ABC").await, 422);
    let body = json!({"state_hash": "0".repeat(64), "server": "x"});
    let r = c.t.call(&b, "POST", "/v1/mcp/returns", Some(body)).await;
    assert_eq!(r.0, 422);
}
