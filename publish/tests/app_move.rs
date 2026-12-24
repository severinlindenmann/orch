//! Moving an app to another workspace (admin only, ORCH-2844): name, code, data and variables kept; the old
//! workspace loses it (list, settings, variables, its private link); rights of the new workspace checked;
//! an operator host name follows only once the setting names the new workspace.
mod common;
use common::*;
use orch_publish::cli::{self, Admin, AdminWhat};
use orch_publish::config::AppHost;
use orch_publish::{new_state, public_router};
use serde_json::{json, Value};
use std::future::IntoFuture;

const OPEN_TOML: &str = "name = \"site\"\nstack = \"static\"\nabout = \"x\"\npublic = true\n";
const LINK_TOML: &str = "name = \"site\"\nstack = \"static\"\nabout = \"x\"\n";
const HOST: &str = "travel.example.test";

const ENV_APP: &str = r#"import os
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = ("health" if self.path == "/health" else os.environ.get("GREETING", "-")).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
HTTPServer((os.environ["HOST"], int(os.environ["PORT"])), H).serve_forever()
"#;

async fn names(t: &T, ws: &(String, String)) -> Vec<String> {
    let r = t.api(ws, "GET", "/v1/apps", vec![]).await;
    assert_eq!(r.status, 200, "{}", r.text());
    r.json()["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|a| a["name"].as_str().unwrap().to_string())
        .collect()
}

async fn open_link(t: &T, tok: &str) -> Resp {
    call(
        &t.public,
        "GET",
        &format!("/a/site/?token={tok}"),
        &[],
        vec![],
    )
    .await
}

async fn page(t: &T) -> String {
    call(&t.public, "GET", "/a/trip/x", &[], vec![])
        .await
        .text()
}

async fn on_host(t: &T) -> Resp {
    call(&t.public, "GET", "/", &[("host", HOST)], vec![]).await
}

async fn preview(t: &T, app: &str, to: &str) -> Resp {
    t.adm(
        "GET",
        &format!("/admin/api/apps/{app}/move?to={to}"),
        Value::Null,
    )
    .await
}

async fn mv(t: &T, app: &str, to: &str) -> Resp {
    t.adm(
        "POST",
        &format!("/admin/api/apps/{app}/move"),
        json!({ "to": to }),
    )
    .await
}

#[tokio::test]
async fn move_keeps_name_variables_and_data_and_the_old_workspace_loses_it() {
    let t = setup();
    let a = t.workspace("Fern", all_rights()).await;
    let b = t.workspace("Personal", all_rights()).await;
    let toml = py_toml("trip", "public = true");
    let r = t
        .api(
            &a,
            "PUT",
            "/v1/apps/trip?days=7",
            bundle(&[("app.toml", &toml), ("main.py", ENV_APP)]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let r = t
        .api(
            &a,
            "PATCH",
            "/v1/apps/trip/env",
            json!({"set": {"GREETING": "hallo"}})
                .to_string()
                .into_bytes(),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let data = t.st.cfg.app_data_dir("trip");
    std::fs::create_dir_all(&data).unwrap();
    std::fs::write(data.join("trips.sqlite"), "rows").unwrap();
    assert_eq!(page(&t).await, "hallo");

    // the preview changes nothing
    let p = preview(&t, "trip", &b.0).await;
    assert_eq!(p.status, 200, "{}", p.text());
    let j = p.json();
    assert_eq!(j["dry_run"], true);
    assert_eq!(
        (j["from"].as_str(), j["to"].as_str()),
        (Some(&*a.0), Some(&*b.0))
    );
    assert_eq!(
        (j["from_name"].as_str(), j["to_name"].as_str()),
        (Some("Fern"), Some("Personal"))
    );
    assert_eq!(j["hosts"], json!([]));
    assert_eq!(names(&t, &a).await, ["trip"]);
    assert!(names(&t, &b).await.is_empty());

    let m = mv(&t, "trip", &b.0).await;
    assert_eq!(m.status, 200, "{}", m.text());
    assert_eq!(m.json()["dry_run"], false);
    assert!(names(&t, &a).await.is_empty(), "gone from the old list");
    assert_eq!(names(&t, &b).await, ["trip"]);
    // not restarted, same variables, same data
    assert_eq!(page(&t).await, "hallo");
    assert_eq!(
        std::fs::read_to_string(data.join("trips.sqlite")).unwrap(),
        "rows"
    );
    let g = t.api(&b, "GET", "/v1/apps/trip/env", vec![]).await;
    assert_eq!(g.status, 200, "{}", g.text());
    assert_eq!(g.json()["vars"][0]["name"], "GREETING");
    // the old workspace cannot see or change it any more, nor take the name back
    assert_eq!(
        t.api(&a, "GET", "/v1/apps/trip/env", vec![]).await.status,
        404
    );
    assert_eq!(
        t.api(&a, "DELETE", "/v1/apps/trip", vec![]).await.status,
        404
    );
    let again = t
        .api(
            &a,
            "PUT",
            "/v1/apps/trip?days=7",
            bundle(&[("app.toml", &toml), ("main.py", ENV_APP)]),
        )
        .await;
    assert!(again.status.as_u16() >= 400, "{}", again.text());
    assert_eq!(page(&t).await, "hallo");
    // a second move to the same place is refused
    assert_eq!(mv(&t, "trip", &b.0).await.status, 409);
}

#[tokio::test]
async fn move_refuses_without_the_rights_and_for_unknown_names() {
    let t = setup();
    let a = t.workspace("A", all_rights()).await;
    let no_public = t.workspace("B", basic_rights()).await;
    let no_apps = t
        .workspace(
            "C",
            json!({"files": true, "apps": false, "permanent": false, "public": true}),
        )
        .await;
    let r = t
        .api(
            &a,
            "PUT",
            "/v1/apps/site",
            bundle(&[("app.toml", OPEN_TOML), ("index.html", "hi")]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());

    for (resp, code) in [
        (mv(&t, "site", &no_public.0).await, 403),
        (preview(&t, "site", &no_public.0).await, 403),
        (mv(&t, "site", &no_apps.0).await, 403),
        (mv(&t, "site", "ws_nope").await, 404),
        (mv(&t, "nope", &no_public.0).await, 404),
        (mv(&t, "site", &a.0).await, 409),
    ] {
        assert_eq!(resp.status, code, "{}", resp.text());
    }
    // the admin token is needed
    let r = call(
        &t.admin,
        "POST",
        "/admin/api/apps/site/move",
        &[("content-type", "application/json")],
        json!({"to": no_public.0}).to_string().into_bytes(),
    )
    .await;
    assert_eq!(r.status, 401);
    // and the move route does not exist on the public listener
    let r = call(
        &t.public,
        "POST",
        "/admin/api/apps/site/move",
        &[
            ("x-orch-admin", ADMIN),
            ("content-type", "application/json"),
        ],
        json!({"to": no_public.0}).to_string().into_bytes(),
    )
    .await;
    assert_ne!(r.status, 200);
    assert_eq!(names(&t, &a).await, ["site"], "nothing moved");
}

#[tokio::test]
async fn an_app_behind_a_private_link_moves_without_the_public_right_and_its_old_link_stops() {
    let t = setup();
    let a = t.workspace("A", all_rights()).await;
    let b = t.workspace("B", basic_rights()).await;
    let r = t
        .api(
            &a,
            "PUT",
            "/v1/apps/site?days=7",
            bundle(&[("app.toml", LINK_TOML), ("index.html", "<h1>secret</h1>")]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let tok = r.json()["view_token"].as_str().unwrap().to_string();
    let before = open_link(&t, &tok).await;
    assert!(
        before.status.is_redirection() || before.status == 200,
        "{}",
        before.status
    );

    let p = preview(&t, "site", &b.0).await;
    assert_eq!(p.json()["link_reset"], true, "{}", p.text());
    let m = mv(&t, "site", &b.0).await;
    assert_eq!(m.status, 200, "{}", m.text());
    let after = open_link(&t, &tok).await;
    assert!(
        !after.status.is_redirection() && after.status != 200,
        "old link still works: {}",
        after.status
    );
    assert!(!after.text().contains("secret"));

    // the new workspace makes a new link, and it works
    let r = t
        .api(&b, "PATCH", "/v1/apps/site?new_token=1", vec![])
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let new = r.json()["view_token"].as_str().unwrap().to_string();
    let s = open_link(&t, &new).await.status;
    assert!(s.is_redirection() || s == 200, "{s}");
}

#[tokio::test]
async fn an_own_host_name_follows_once_the_setting_names_the_new_workspace() {
    let t0 = setup();
    let a = t0.workspace("A", all_rights()).await;
    let b = t0.workspace("B", all_rights()).await;
    let with_host = |ws: &str| {
        let mut cfg = t0.st.cfg.clone();
        cfg.app_hosts = vec![AppHost {
            host: HOST.into(),
            app: "site".into(),
            workspace: ws.into(),
        }];
        let st = new_state(cfg).unwrap();
        T {
            public: public_router(st.clone()),
            admin: orch_publish::admin::router(st.clone()),
            private: t0.private.clone(),
            st,
            dir: tempfile::tempdir().unwrap(),
        }
    };
    let t = with_host(&a.0);
    let r = t
        .api(
            &a,
            "PUT",
            "/v1/apps/site",
            bundle(&[("app.toml", OPEN_TOML), ("index.html", "<h1>trip</h1>")]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(on_host(&t).await.status, 200);

    let p = preview(&t, "site", &b.0).await;
    let h = &p.json()["hosts"][0];
    assert_eq!(h["host"], HOST);
    assert_eq!(h["line_now"], format!("{HOST}=site@{}", a.0));
    assert_eq!(h["line_after"], format!("{HOST}=site@{}", b.0));
    assert_eq!(h["ready"], false);

    assert_eq!(mv(&t, "site", &b.0).await.status, 200);
    // the old setting no longer serves it
    assert_eq!(on_host(&t).await.status, 404);
    // after the operator changed the line and restarted: served again
    let t2 = with_host(&b.0);
    let r = on_host(&t2).await;
    assert_eq!(r.status, 200);
    assert!(r.text().contains("<h1>trip</h1>"));
    let list = t2.api(&b, "GET", "/v1/apps", vec![]).await.json();
    assert_eq!(list["items"][0]["url"], format!("https://{HOST}"));
}

#[tokio::test]
async fn admin_command_moves_with_a_dry_run_and_says_the_host_line() {
    let t = setup();
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}", l.local_addr().unwrap());
    tokio::spawn(axum::serve(l, t.admin.clone()).into_future());
    let a = t.workspace("Fern", all_rights()).await;
    let b = t.workspace("Personal", all_rights()).await;
    let r = t
        .api(
            &a,
            "PUT",
            "/v1/apps/site",
            bundle(&[("app.toml", OPEN_TOML), ("index.html", "hi")]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let go = |dry_run| {
        cli::run_admin_at(
            Admin {
                what: AdminWhat::AppsMove {
                    name: "site".into(),
                    to: b.0.clone(),
                },
                dry_run,
                ..Default::default()
            },
            &url,
            ADMIN,
        )
    };
    let out = go(true).await.unwrap();
    assert!(
        out.starts_with(&format!(
            "Dry run: app site would move from {} (Fern) to {} (Personal).",
            a.0, b.0
        )),
        "{out}"
    );
    assert_eq!(names(&t, &a).await, ["site"]);
    let out = go(false).await.unwrap();
    assert!(out.starts_with("Moved app site from"), "{out}");
    assert!(
        out.contains("keeps its name, code, data and variables"),
        "{out}"
    );
    assert_eq!(names(&t, &b).await, ["site"]);
    let e = go(false).await.unwrap_err();
    assert!(e.contains("already belongs") && e.contains("409"), "{e}");
}

#[test]
fn move_words_name_the_exact_host_line() {
    let v = json!({"name": "travel", "from": "ws_a", "from_name": "Fern", "to": "ws_b", "to_name": "",
        "dry_run": true, "link_reset": false, "open_address_reset": false,
        "hosts": [{"host": "travel.severin.io", "line_now": "travel.severin.io=travel@ws_a",
                   "line_after": "travel.severin.io=travel@ws_b", "ready": false}]});
    let out = cli::move_text(&v, true);
    assert!(
        out.starts_with("Dry run: app travel would move from ws_a (Fern) to ws_b."),
        "{out}"
    );
    assert!(
        out.contains(
            "\n  travel.severin.io=travel@ws_b\ninstead of\n  travel.severin.io=travel@ws_a\n"
        ),
        "{out}"
    );
    assert!(out.contains("restarted"), "{out}");
}

/// Codex review: a delete, stop or restart by the old workspace that passed its owner check before the
/// move and waited for the app lock must not touch the app once it belongs to the new workspace.
#[tokio::test]
async fn a_request_of_the_old_workspace_queued_behind_the_move_is_refused() {
    let t = setup();
    let a = t.workspace("A", all_rights()).await;
    let b = t.workspace("B", all_rights()).await;
    let r = t
        .api(
            &a,
            "PUT",
            "/v1/apps/site",
            bundle(&[("app.toml", OPEN_TOML), ("index.html", "hi")]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    for (method, uri) in [
        ("DELETE", "/v1/apps/site"),
        ("POST", "/v1/apps/site/stop"),
        ("POST", "/v1/apps/site/restart"),
    ] {
        let g = t.st.app_lock.lock().await;
        let (router, auth, ws) = (t.public.clone(), format!("Bearer {}", a.1), a.0.clone());
        let req = tokio::spawn(async move {
            call(
                &router,
                method,
                uri,
                &[("x-orch-workspace", &ws), ("authorization", &auth)],
                vec![],
            )
            .await
        });
        // let it pass the first owner check and wait for the lock
        for _ in 0..50 {
            tokio::task::yield_now().await;
        }
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
        // the move lands while it waits (what move_to writes under this lock)
        {
            let c = t.st.db.lock().unwrap();
            let mut row = orch_publish::db::get_app(&c, "site").unwrap().unwrap();
            let back = row.workspace.clone();
            row.workspace = if back == a.0 {
                b.0.clone()
            } else {
                a.0.clone()
            };
            orch_publish::db::put_app(&c, &row, "2026-12-02T00:00:00Z").unwrap();
        }
        drop(g);
        let r = req.await.unwrap();
        assert_eq!(r.status, 404, "{method} {uri}: {}", r.text());
        assert_eq!(names(&t, &b).await, ["site"], "{method} {uri}");
        assert_eq!(
            call(&t.public, "GET", "/a/site/", &[], vec![]).await.status,
            200
        );
        // give it back to A for the next round
        let c = t.st.db.lock().unwrap();
        let mut row = orch_publish::db::get_app(&c, "site").unwrap().unwrap();
        row.workspace = a.0.clone();
        orch_publish::db::put_app(&c, &row, "2026-12-02T00:00:00Z").unwrap();
    }
}

/// ORCH-5603: a move is one more app for the receiving workspace, so the app limit of a deploy holds here too.
#[tokio::test]
async fn move_into_a_workspace_at_its_app_limit_is_refused() {
    let t = setup_with(|c| c.workspace_max_apps = 1);
    let a = t.workspace("Fern", all_rights()).await;
    let b = t.workspace("Personal", all_rights()).await;
    for (ws, name) in [(&a, "site"), (&b, "other")] {
        let toml = format!("name = \"{name}\"\nstack = \"static\"\nabout = \"x\"\n");
        let files = bundle(&[("app.toml", &toml), ("index.html", "x")]);
        let r = t.api(ws, "PUT", &format!("/v1/apps/{name}"), files).await;
        assert_eq!(r.status, 200, "{}", r.text());
    }
    // the dry run says so, and the move itself changes nothing
    for r in [preview(&t, "site", &b.0).await, mv(&t, "site", &b.0).await] {
        assert_eq!(r.status, 507, "{}", r.text());
        assert_eq!(r.json()["error"], "quota_exceeded");
        assert!(r.text().contains("already has 1 apps"), "{}", r.text());
    }
    assert_eq!(names(&t, &a).await, ["site"]);
    assert_eq!(names(&t, &b).await, ["other"]);
    // with room again the same move works
    let r = t.api(&b, "DELETE", "/v1/apps/other", vec![]).await;
    assert_eq!(r.status, 204, "{}", r.text());
    assert_eq!(mv(&t, "site", &b.0).await.status, 200);
    assert_eq!(names(&t, &b).await, ["site"]);
}
