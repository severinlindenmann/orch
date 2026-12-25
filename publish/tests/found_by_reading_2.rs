//! Second round of faults found by reading `publish/src` (ORCH-5127). Each test fails without its fix.
mod common;
use common::*;
use orch_publish::config::AppHost;
use orch_publish::{new_state, public_router};
use serde_json::json;

const PRIVATE_TOML: &str = "name = \"site\"\nstack = \"static\"\nabout = \"x\"\n";
const HOST: &str = "travel.example.test";

/// A server where `HOST` belongs to the private static app `site`; returns it with the app's view token.
async fn private_site_on_its_host() -> (T, String) {
    let t0 = setup();
    let ws = t0.workspace("A", all_rights()).await;
    let mut cfg = t0.st.cfg.clone();
    cfg.app_hosts = vec![AppHost {
        host: HOST.into(),
        app: "site".into(),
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
    let tok = deploy_private_site(&t, &ws).await;
    (t, tok)
}

async fn deploy_private_site(t: &T, ws: &(String, String)) -> String {
    let r = t
        .api(
            ws,
            "PUT",
            "/v1/apps/site?days=7",
            bundle(&[
                ("app.toml", PRIVATE_TOML),
                ("index.html", "<h1>home</h1>"),
                ("reset.html", "<h1>reset page</h1>"),
            ]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    r.json()["view_token"].as_str().unwrap().to_string()
}

async fn on_host(t: &T, uri: &str, headers: &[(&str, &str)]) -> Resp {
    let mut h = vec![("host", HOST)];
    h.extend_from_slice(headers);
    call(&t.public, "GET", uri, &h, vec![]).await
}

/// The `orch_app=<key>` pair the host hands out for the view token.
async fn host_cookie(t: &T, tok: &str) -> String {
    let r = on_host(t, &format!("/?token={tok}"), &[]).await;
    assert_eq!(r.status, 302, "{}", r.text());
    let set = r.headers["set-cookie"].to_str().unwrap();
    set.split(';').next().unwrap().to_string()
}

// 1a. `apps.rs` `host_inner`: every `token=` in the address was taken as the view link. A page of the app that has a
// `token` parameter of its own (a reset or invite link) answered 401 to a signed-in visitor.
#[tokio::test]
async fn an_apps_own_token_parameter_is_not_a_wrong_view_link_on_its_host() {
    let (t, tok) = private_site_on_its_host().await;
    let cookie = host_cookie(&t, &tok).await;
    let r = on_host(&t, "/reset.html?token=abc123", &[("cookie", &cookie)]).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert!(r.text().contains("reset page"));
    // without the cookie a wrong token stays a refusal
    let r = on_host(&t, "/reset.html?token=abc123", &[]).await;
    assert_eq!(r.status, 401);
    assert!(!r.text().contains("reset page"));
}

// 1b. `apps.rs` `handle_inner`: the same under `/a/<name>/`.
#[tokio::test]
async fn an_apps_own_token_parameter_is_not_a_wrong_view_link_under_a() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let tok = deploy_private_site(&t, &ws).await;
    let cookie = format!("orch_app_site={tok}");
    let r = call(
        &t.public,
        "GET",
        "/a/site/reset.html?token=abc123",
        &[("cookie", &cookie)],
        vec![],
    )
    .await;
    // the signed-in visitor moves to the app's secret address, with the app's own parameter kept
    assert_eq!(r.status, 302, "{}", r.text());
    let loc = r.headers["location"].to_str().unwrap().to_string();
    assert!(loc.starts_with("/a/site/~"), "{loc}");
    assert!(loc.ends_with("/reset.html?token=abc123"), "{loc}");
    let page = call(&t.public, "GET", &loc, &[], vec![]).await;
    assert_eq!(page.status, 200);
    assert!(page.text().contains("reset page"));
    // without the cookie a wrong token stays a refusal
    let r = call(
        &t.public,
        "GET",
        "/a/site/reset.html?token=abc123",
        &[],
        vec![],
    )
    .await;
    assert_eq!(r.status, 401);
}

// 2. `apps.rs` `host_inner`: only the first `orch_app` cookie was looked at. A cookie of that name set for the whole
// domain by a sibling name stands before the real one (longer path or older) and locked the visitor out.
#[tokio::test]
async fn a_foreign_cookie_before_the_real_one_does_not_lock_the_visitor_out() {
    let (t, tok) = private_site_on_its_host().await;
    let cookie = host_cookie(&t, &tok).await;
    let both = format!("orch_app=tossed; {cookie}");
    let r = on_host(&t, "/", &[("cookie", &both)]).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert!(r.text().contains("home"));
    // a wrong cookie alone is still refused
    let r = on_host(&t, "/", &[("cookie", "orch_app=tossed")]).await;
    assert_eq!(r.status, 401);
}

// 3. `admin.rs` `ws_patch`: `{"rights": {"public": true}}` set every right it did not name to false, so a
// workspace lost its files and apps rights by a change to another one.
#[tokio::test]
async fn a_rights_change_keeps_the_rights_it_does_not_name() {
    let t = setup();
    let (id, _) = t.workspace("A", basic_rights()).await;
    let uri = format!("/admin/api/workspaces/{id}");
    let r = t
        .adm("PATCH", &uri, json!({"rights": {"public": true}}))
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(
        r.json()["rights"],
        json!({"files": true, "apps": true, "permanent": false, "public": true, "raw": false})
    );
    // plain download links, once on, stay on when another right changes
    t.adm("PATCH", &uri, json!({"rights": {"raw": true}})).await;
    let r = t
        .adm("PATCH", &uri, json!({"rights": {"public": false}}))
        .await;
    assert_eq!(r.json()["rights"]["raw"], true, "{}", r.text());
    // a full set from before `raw` replaces all of them, and takes `raw` back
    let r = t.adm("PATCH", &uri, json!({"rights": all_rights()})).await;
    assert_eq!(r.json()["rights"]["raw"], false, "{}", r.text());
    assert_eq!(r.json()["rights"]["permanent"], true);
    let now = r.json()["rights"].clone();
    // a right that is not true or false is refused, and nothing changes
    let r = t
        .adm("PATCH", &uri, json!({"rights": {"apps": "no"}}))
        .await;
    assert_eq!(r.status, 422, "{}", r.text());
    let r = t.adm("PATCH", &uri, json!({"name": "A2"})).await;
    assert_eq!(r.json()["rights"], now);
}

// 4. `admin.rs`: approve, keep current and move read their JSON body before the admin key was checked. A call
// without the key got 415 or 422 as plain text instead of 401, and a wrong body had no `message` for the
// `admin` command to show.
#[tokio::test]
async fn the_admin_key_is_checked_before_the_body() {
    let t = setup();
    let (id, _) = t.workspace("A", basic_rights()).await;
    let routes = [
        ("POST", "/admin/api/apps/site/move".to_string()),
        (
            "POST",
            format!("/admin/api/workspaces/{id}/profile/approve"),
        ),
        ("POST", format!("/admin/api/workspaces/{id}/profile/reject")),
        ("GET", "/admin/api/apps/site/move".to_string()),
    ];
    for (method, uri) in &routes {
        // no key, no body
        let r = call(&t.admin, method, uri, &[], vec![]).await;
        assert_eq!(r.status, 401, "{method} {uri}: {}", r.text());
        assert_eq!(r.json()["error"], "unauthorized", "{method} {uri}");
        // the key, but not the body the route needs: a refusal in the API's own form
        let r = call(&t.admin, method, uri, &[("x-orch-admin", ADMIN)], vec![]).await;
        assert_eq!(r.status, 422, "{method} {uri}: {}", r.text());
        assert_eq!(r.json()["error"], "invalid", "{method} {uri}");
        assert!(r.json()["message"].is_string(), "{method} {uri}");
    }
}

// 5. `web.rs` `inline`: one lone backtick or `**` turned the rest of the line into code or bold text.
#[test]
fn a_lone_backtick_or_double_star_is_plain_text() {
    let page = orch_publish::web::markdown_page("t", "Press the ` key, then type 2 ** 3.\n");
    assert!(!page.contains("<code>"), "{page}");
    assert!(!page.contains("<strong>"), "{page}");
    assert!(
        page.contains("Press the ` key, then type 2 ** 3."),
        "{page}"
    );
    // pairs still work, also next to a lone one
    let page = orch_publish::web::markdown_page("t", "`a` and **b** and ` and **\n");
    assert!(
        page.contains("<code>a</code> and <strong>b</strong> and ` and **"),
        "{page}"
    );
}

// 6. `web.rs` `markdown_page`: a numbered list came out as one run-on paragraph ("1. one 2. two").
#[test]
fn a_numbered_list_is_a_list() {
    let page = orch_publish::web::markdown_page(
        "t",
        "Steps:\n\n1. one\n2. **two**\n\nDone 1. not a list\n",
    );
    assert!(
        page.contains("<ol>\n<li>one</li>\n<li><strong>two</strong></li>\n</ol>\n"),
        "{page}"
    );
    assert!(page.contains("<p>Done 1. not a list</p>"), "{page}");
    // a bullet list after a numbered one starts its own list
    let page = orch_publish::web::markdown_page("t", "1. one\n- two\n");
    assert!(
        page.contains("<ol>\n<li>one</li>\n</ol>\n<ul>\n<li>two</li>\n</ul>\n"),
        "{page}"
    );
}
