//! Apps on their own host name (ORCH-2646): own origin, no sandbox, host-only cookies, operator-assigned.
mod common;
use common::*;
use orch_publish::config::{parse_app_hosts, AppHost};
use orch_publish::{new_state, public_router};

const STATIC_TOML: &str = "name = \"site\"\nstack = \"static\"\nabout = \"x\"\n";
const OPEN_TOML: &str = "name = \"site\"\nstack = \"static\"\nabout = \"x\"\npublic = true\n";
const HOST: &str = "travel.example.test";

/// A server where `HOST` belongs to app `app` of a new workspace "A"; returns it with that workspace.
async fn with_host(app: &str) -> (T, (String, String)) {
    let t0 = setup();
    let ws = t0.workspace("A", all_rights()).await;
    let mut cfg = t0.st.cfg.clone();
    cfg.app_hosts = vec![AppHost {
        host: HOST.into(),
        app: app.into(),
        workspace: ws.0.clone(),
    }];
    let st = new_state(cfg).unwrap();
    let t = T {
        public: public_router(st.clone()),
        admin: t0.admin.clone(),
        private: t0.private.clone(),
        st,
        dir: t0.dir,
    };
    (t, ws)
}

async fn deploy(t: &T, ws: &(String, String), name: &str, files: &[(&str, &str)], q: &str) -> Resp {
    t.api(ws, "PUT", &format!("/v1/apps/{name}{q}"), bundle(files))
        .await
}

async fn on_host(t: &T, method: &str, uri: &str, headers: &[(&str, &str)]) -> Resp {
    let mut h = vec![("host", HOST)];
    h.extend_from_slice(headers);
    call(&t.public, method, uri, &h, vec![]).await
}

fn csp(r: &Resp) -> Vec<String> {
    r.headers
        .get_all("content-security-policy")
        .iter()
        .map(|v| v.to_str().unwrap().to_string())
        .collect()
}

#[test]
fn app_hosts_setting_is_parsed_and_bad_entries_refused() {
    let h = parse_app_hosts(
        "Travel.Example.com.=travel@ws_1, b.example.com=b@ws_2",
        "https://publish.example.com",
    )
    .unwrap();
    assert_eq!(h.len(), 2);
    assert_eq!(h[0].host, "travel.example.com");
    assert_eq!(
        (h[0].app.as_str(), h[0].workspace.as_str()),
        ("travel", "ws_1")
    );
    assert!(parse_app_hosts("", "https://p.example.com")
        .unwrap()
        .is_empty());
    for bad in [
        "travel.example.com=travel",                 // no workspace
        "travel.example.com",                        // no app
        "localhost=travel@ws_1",                     // no dot
        "a_b.example.com=travel@ws_1",               // bad character
        "-a.example.com=travel@ws_1",                // label starts with -
        "publish.example.com=travel@ws_1",           // the server's own host
        "a.example.com=x@ws_1 a.example.com=y@ws_2", // twice
        "a.example.com=@ws_1",
        "a.example.com=x@",
    ] {
        assert!(
            parse_app_hosts(bad, "https://publish.example.com").is_err(),
            "{bad} was accepted"
        );
    }
}

#[test]
fn a_refused_app_hosts_setting_stops_the_start() {
    let mut c = orch_publish::Config::new(std::env::temp_dir(), "t".into());
    c.app_hosts_error = Some("ORCH_PUBLISH_APP_HOSTS entry 'x' has no '='".into());
    assert!(c.validate().is_err());
}

#[tokio::test]
async fn static_app_on_its_own_host_has_no_sandbox_and_nothing_of_publish() {
    let (t, ws) = with_host("site").await;
    let r = deploy(
        &t,
        &ws,
        "site",
        &[
            ("app.toml", OPEN_TOML),
            ("index.html", "<h1>hi</h1>"),
            ("v1/apps", "mine"),
            ("my file.txt", "spaced"),
        ],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["url"], format!("https://{HOST}"));
    let p = on_host(&t, "GET", "/", &[]).await;
    assert_eq!(p.status, 200, "{}", p.text());
    assert!(p.text().contains("<h1>hi</h1>"));
    assert!(csp(&p).is_empty(), "{:?}", csp(&p));
    assert!(p.headers.get("access-control-allow-origin").is_none());
    // the port and a trailing dot do not matter
    let p = call(
        &t.public,
        "GET",
        "/",
        &[("host", "TRAVEL.example.test.:443")],
        vec![],
    )
    .await;
    assert!(p.text().contains("<h1>hi</h1>"));
    // publish's own routes do not answer on the app's host: the path belongs to the app
    let p = on_host(&t, "GET", "/v1/apps", &[]).await;
    assert_eq!(p.text(), "mine");
    assert_eq!(on_host(&t, "GET", "/health", &[]).await.status, 404);
    assert_eq!(on_host(&t, "GET", "/a/site/", &[]).await.status, 404);
    // the old address moves there (temporary, not cached), path and query kept
    let r = call(&t.public, "GET", "/a/site/x/y?q=1", &[], vec![]).await;
    assert_eq!(r.status, 307);
    assert_eq!(r.headers["location"], format!("https://{HOST}/x/y?q=1"));
    assert_eq!(r.headers["cache-control"], "no-store");
    // an open app on the internet never had a secret address: a `~` path is its own and stays (ORCH-5616)
    let r = call(&t.public, "GET", "/a/site/~x/page", &[], vec![]).await;
    assert_eq!(r.headers["location"], format!("https://{HOST}/~x/page"));
    // escapes stay escapes (a %3F is not a query, a %23 not a fragment)
    let r = call(&t.public, "GET", "/a/site/a%3Fb%23c%25d%C3%A4", &[], vec![]).await;
    assert_eq!(
        r.headers["location"],
        format!("https://{HOST}/a%3Fb%23c%25d%C3%A4")
    );
    // file names with escapes are found on the host; an escaped .. is still refused
    let p = on_host(&t, "GET", "/my%20file.txt", &[]).await;
    assert_eq!(p.text(), "spaced");
    assert_eq!(
        on_host(&t, "GET", "/%2e%2e/app.toml", &[]).await.status,
        404
    );
    // other apps on the shared host stay sandboxed under /a/
    let other = OPEN_TOML.replace("site", "other");
    deploy(
        &t,
        &ws,
        "other",
        &[("app.toml", &other), ("index.html", "o")],
        "",
    )
    .await;
    let r = call(&t.public, "GET", "/a/other/", &[], vec![]).await;
    assert_eq!(r.status, 200);
    assert!(csp(&r).iter().any(|c| c.starts_with("sandbox")));
    assert!(r.headers.get("location").is_none());
}

#[tokio::test]
async fn host_answers_nothing_when_another_workspace_owns_the_name() {
    let (t, _a) = with_host("site").await;
    // the name "site" belongs to workspace B, not the one the operator named
    let b = t.workspace("B", all_rights()).await;
    let d = deploy(
        &t,
        &b,
        "site",
        &[("app.toml", OPEN_TOML), ("index.html", "from B")],
        "",
    )
    .await;
    assert_eq!(d.status, 200, "{}", d.text());
    let r = on_host(&t, "GET", "/", &[]).await;
    assert_eq!(r.status, 404);
    assert!(!r.text().contains("from B"));
    // and B's app keeps its usual sandboxed address
    let r = call(&t.public, "GET", "/a/site/", &[], vec![]).await;
    assert_eq!(r.status, 200);
}

#[tokio::test]
async fn private_app_on_its_own_host_uses_a_host_only_cookie() {
    let (t, ws) = with_host("site").await;
    let r = deploy(
        &t,
        &ws,
        "site",
        &[("app.toml", STATIC_TOML), ("index.html", "<h1>secret</h1>")],
        "?days=7",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let tok = r.json()["view_token"].as_str().unwrap().to_string();
    // nothing without the cookie
    let p = on_host(&t, "GET", "/", &[]).await;
    assert_eq!(p.status, 401);
    assert!(!p.text().contains("secret"));
    assert_eq!(
        on_host(&t, "GET", "/?token=apv_nope", &[]).await.status,
        401
    );
    // the token becomes a host-only cookie, the address loses it
    let r = on_host(&t, "GET", &format!("/a/b?token={tok}&x=1"), &[]).await;
    assert_eq!(r.status, 302);
    assert_eq!(r.headers["location"], format!("https://{HOST}/a/b?x=1"));
    assert_eq!(r.headers["cache-control"], "private, no-store");
    assert_eq!(r.headers["referrer-policy"], "no-referrer");
    let set = r.headers["set-cookie"].to_str().unwrap().to_string();
    assert!(set.starts_with("orch_app=") && set.contains("HttpOnly"));
    assert!(set.contains("SameSite=Lax") && set.contains("Path=/") && set.contains("Secure"));
    assert!(!set.to_ascii_lowercase().contains("domain"));
    let c = set.split(';').next().unwrap().to_string();
    let cap = c.trim_start_matches("orch_app=").to_string();
    let ok = on_host(&t, "GET", "/", &[("cookie", &c)]).await;
    assert_eq!(ok.status, 200);
    assert!(ok.text().contains("secret"));
    assert_eq!(ok.headers["cache-control"], "private, no-store");
    assert!(csp(&ok).is_empty());
    // a wrong cookie is refused
    assert_eq!(
        on_host(&t, "GET", "/", &[("cookie", "orch_app=00")])
            .await
            .status,
        401
    );
    // an old capability address is redeemed the same way
    let r = on_host(&t, "GET", &format!("/~{cap}/page"), &[]).await;
    assert_eq!(r.status, 302);
    assert_eq!(r.headers["location"], format!("https://{HOST}/page"));
    // a path that looks like another site stays on the app's host
    for evil in ["//evil.test/x", "/\\evil.test/x"] {
        let r = on_host(&t, "GET", &format!("/~{cap}{evil}"), &[]).await;
        assert_eq!(r.status, 302, "{evil}");
        assert_eq!(
            r.headers["location"],
            format!("https://{HOST}/evil.test/x"),
            "{evil}"
        );
    }
    // writes with the cookie only from the app's own origin
    for (hdr, val, ok) in [
        ("origin", "https://other.example.test", false),
        ("sec-fetch-site", "same-site", false),
        ("sec-fetch-site", "cross-site", false),
        ("origin", "https://travel.example.test", true),
        ("sec-fetch-site", "same-origin", true),
    ] {
        let r = on_host(&t, "POST", "/", &[("cookie", &c), (hdr, val)]).await;
        assert_eq!(r.status == 401, !ok, "{hdr}: {val}");
    }
    assert_eq!(
        on_host(&t, "GET", "/~0123456789abcdef0123456789abcdef/", &[])
            .await
            .status,
        401
    );
    // the shared address carries the token over to the host
    let r = call(
        &t.public,
        "GET",
        &format!("/a/site/?token={tok}"),
        &[],
        vec![],
    )
    .await;
    assert_eq!(r.status, 307);
    assert_eq!(
        r.headers["location"],
        format!("https://{HOST}/?token={tok}")
    );
    assert!(r.headers.get("set-cookie").is_none());
    // a new view token logs the old cookie out
    let r2 = deploy(
        &t,
        &ws,
        "site",
        &[("app.toml", STATIC_TOML), ("index.html", "<h1>secret</h1>")],
        "?days=7&new_token=1",
    )
    .await;
    assert_eq!(r2.status, 200, "{}", r2.text());
    let new = r2.json()["view_token"].as_str().unwrap().to_string();
    assert_ne!(new, tok);
    assert_eq!(on_host(&t, "GET", "/", &[("cookie", &c)]).await.status, 401);
    let r = on_host(&t, "GET", &format!("/?token={new}"), &[]).await;
    let c2 = r.headers["set-cookie"].to_str().unwrap();
    let c2 = c2.split(';').next().unwrap().to_string();
    assert_eq!(
        on_host(&t, "GET", "/", &[("cookie", &c2)]).await.status,
        200
    );
}

const COOKIE_APP: &str = r#"import os, json
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({k.lower(): v for k, v in self.headers.items()}).encode()
        self.send_response(200)
        for c in ["orch_app=1; Path=/", "ORCH_x=1", "d=1; Path=/; Domain=example.test", "e=1; domain", "sess=1; Path=/; HttpOnly; Secure",
                  "__Host-s=1; Path=/; Secure", "deep=1; Path=/x"]:
            self.send_header("Set-Cookie", c)
        self.send_header("Clear-Site-Data", '"cookies"')
        self.send_header("Service-Worker-Allowed", "/")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
"#;

#[tokio::test]
async fn proxied_app_on_its_own_host_keeps_its_cookies_and_service_worker() {
    let (t, ws) = with_host("trip").await;
    let toml = py_toml("trip", "public = true");
    let d = deploy(
        &t,
        &ws,
        "trip",
        &[("app.toml", &toml), ("main.py", COOKIE_APP)],
        "",
    )
    .await;
    assert_eq!(d.status, 200, "{}", d.text());
    let r = on_host(
        &t,
        "GET",
        "/api/me",
        &[
            ("cookie", "orch_app=x; orch_admin=y; sess=1"),
            ("authorization", "Bearer gps_k3y"),
        ],
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let cookies: Vec<String> = r
        .headers
        .get_all("set-cookie")
        .iter()
        .map(|v| v.to_str().unwrap().to_string())
        .collect();
    assert_eq!(
        cookies,
        vec![
            "sess=1; Path=/; HttpOnly; Secure",
            "__Host-s=1; Path=/; Secure",
            "deep=1; Path=/x"
        ],
        "{cookies:?}"
    );
    assert!(r.headers.get("clear-site-data").is_none());
    assert_eq!(r.headers["service-worker-allowed"], "/");
    assert!(csp(&r).is_empty());
    let h = r.json();
    assert_eq!(h["cookie"], "sess=1");
    assert_eq!(h["authorization"], "Bearer gps_k3y");
    // the backend sees the path without any prefix
    assert!(h.get("host").is_some());
}

/// ORCH-5025: `/_/style.css` on an app's host belongs to the app (404 here), so publish's own notice pages take the
/// sheet from the publish address, and their CSP names that one file.
#[tokio::test]
async fn notice_pages_on_an_apps_host_take_the_style_from_the_publish_address() {
    let (t, ws) = with_host("site").await;
    let sheet = format!("{}/_/style.css", t.st.cfg.public_origin());
    let styled = |r: &Resp, status: u16| {
        assert_eq!(r.status, status, "{}", r.text());
        assert!(
            r.text()
                .contains(&format!("rel=\"stylesheet\" href=\"{sheet}\"")),
            "{}",
            r.text()
        );
        let c = csp(r);
        assert_eq!(c.len(), 1);
        assert!(c[0].contains(&format!("style-src {sheet};")), "{c:?}");
        assert!(c[0].contains("script-src 'self';"), "{c:?}");
    };
    // no app there yet, then a private one, then a paused one
    styled(&on_host(&t, "GET", "/", &[]).await, 404);
    let r = deploy(
        &t,
        &ws,
        "site",
        &[("app.toml", STATIC_TOML), ("index.html", "x")],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let private = on_host(&t, "GET", "/", &[]).await;
    styled(&private, 401);
    assert_eq!(private.headers["cache-control"], "private, no-store");
    assert_eq!(private.headers["x-frame-options"], "DENY");
    // the host itself still answers nothing of publish, and the sheet is there on the publish address
    assert_ne!(
        on_host(&t, "GET", "/_/style.css", &[]).await.headers["content-type"],
        "text/css; charset=utf-8"
    );
    assert_eq!(
        call(&t.public, "GET", "/_/style.css", &[], vec![])
            .await
            .status,
        200
    );
    // on the publish address the page keeps its own relative link and CSP
    let r = call(&t.public, "GET", "/a/nothing/", &[], vec![]).await;
    assert!(r.text().contains("href=\"/_/style.css\""));
    assert!(csp(&r)[0].contains("style-src 'self';"));
}

const PATH_APP: &str = r#"import os
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = self.path.encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
"#;

/// ORCH-5616: only the right view link is orch's; any other `token` parameter is the app's own.
#[tokio::test]
async fn private_app_on_its_own_host_keeps_its_own_token_parameter() {
    let (t, ws) = with_host("trip").await;
    let toml = py_toml("trip", "");
    let d = deploy(
        &t,
        &ws,
        "trip",
        &[("app.toml", &toml), ("main.py", PATH_APP)],
        "?days=7",
    )
    .await;
    assert_eq!(d.status, 200, "{}", d.text());
    let tok = d.json()["view_token"].as_str().unwrap().to_string();
    // the right view link is redeemed: cookie set, only that parameter leaves the address
    let r = on_host(&t, "GET", &format!("/page?token=abc&token={tok}&x=1"), &[]).await;
    assert_eq!(r.status, 302);
    assert_eq!(
        r.headers["location"],
        format!("https://{HOST}/page?token=abc&x=1")
    );
    let set = r.headers["set-cookie"].to_str().unwrap().to_string();
    assert!(set.starts_with("orch_app="), "{set}");
    let c = set.split(';').next().unwrap().to_string();
    // signed in: the app's own `token` parameter reaches the app unchanged
    let r = on_host(&t, "GET", "/page?token=abc&x=1", &[("cookie", &c)]).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.text(), "/page?token=abc&x=1");
    // and so does a path of its own that starts with `~`
    let r = on_host(&t, "GET", "/~me/page", &[("cookie", &c)]).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.text(), "/~me/page");
    // not signed in: a wrong word there opens nothing
    for cookie in [None, Some("orch_app=00")] {
        let h: Vec<(&str, &str)> = cookie.iter().map(|c| ("cookie", *c)).collect();
        for uri in ["/page?token=abc", "/~me/page"] {
            let r = on_host(&t, "GET", uri, &h).await;
            assert_eq!(r.status, 401, "{uri} {cookie:?}");
            assert!(r.text().contains("This app is private"));
        }
    }
    // signed in and the right view link again: still redeemed, never passed on to the app
    let r = on_host(&t, "GET", &format!("/page?token={tok}"), &[("cookie", &c)]).await;
    assert_eq!(r.status, 302);
    assert_eq!(r.headers["location"], format!("https://{HOST}/page"));
    assert!(r.headers.get("set-cookie").is_some());
}
