//! ORCH-4841: in the systemd sandbox apps share the server's network, so only one workspace may have apps.
//! Own test binary with one test: it sets the process-wide sandbox variable.
mod common;
use common::*;
use orch_publish::State;
use serde_json::{json, Value};

const STATIC: &str = "name = \"page\"\nstack = \"static\"\nabout = \"x\"\n";

fn mode(v: Option<&str>) {
    match v {
        Some(v) => std::env::set_var("ORCH_PUBLISH_SANDBOX", v),
        None => std::env::remove_var("ORCH_PUBLISH_SANDBOX"),
    }
}

fn rights(apps: bool) -> Value {
    json!({"rights": {"files": true, "apps": apps, "permanent": true, "public": true}})
}

async fn set_apps(t: &T, ws: &(String, String), apps: bool) -> Resp {
    let uri = format!("/admin/api/workspaces/{}", ws.0);
    t.adm("PATCH", &uri, rights(apps)).await
}

async fn create(t: &T, body: Value) -> Resp {
    t.adm("POST", "/admin/api/workspaces", body).await
}

async fn has_apps_right(t: &T, id: &str) -> bool {
    let r = t.adm("GET", "/admin/api/workspaces", Value::Null).await;
    let items = r.json()["items"].as_array().unwrap().clone();
    let w = items.iter().find(|w| w["id"] == id).unwrap();
    w["rights"]["apps"].as_bool().unwrap()
}

fn log_of(st: &State, app: &str) -> String {
    std::fs::read_to_string(st.cfg.log_path(app)).unwrap_or_default()
}

async fn deploy(t: &T, ws: &(String, String), app: &str) -> Resp {
    let toml = py_toml(app, "public = true");
    let b = bundle(&[("app.toml", &toml), ("main.py", PY_APP)]);
    t.api(ws, "PUT", &format!("/v1/apps/{app}?days=7"), b).await
}

#[tokio::test]
async fn systemd_mode_allows_apps_for_one_workspace_only() {
    // --- a new server: the second workspace is refused the right
    mode(Some("systemd"));
    let t = setup();
    let a = t.workspace("First", all_rights()).await;
    let r = create(
        &t,
        json!({"name": "Second", "rights": {"files": true, "apps": true}}),
    )
    .await;
    assert_eq!(r.status, 409, "{}", r.text());
    assert!(r.text().contains("Only one workspace can have apps"));
    // no rights named: made without apps
    let r = create(&t, json!({"name": "Second"})).await;
    assert_eq!(r.status, 201, "{}", r.text());
    let (id, tok) = (r.json()["id"].clone(), r.json()["token"].clone());
    let b = (
        id.as_str().unwrap().to_string(),
        tok.as_str().unwrap().to_string(),
    );
    assert!(!has_apps_right(&t, &b.0).await);
    assert_eq!(set_apps(&t, &b, true).await.status, 409);
    assert!(!has_apps_right(&t, &b.0).await);
    // the one that has it can be saved again, and the right can go over when no app is left
    assert_eq!(set_apps(&t, &a, true).await.status, 200);
    assert_eq!(set_apps(&t, &a, false).await.status, 200);
    // not while a deploy of the first one still runs
    t.st.deploys.lock().unwrap().insert(a.0.clone());
    assert_eq!(set_apps(&t, &b, true).await.status, 409);
    t.st.deploys.lock().unwrap().remove(&a.0);
    assert_eq!(set_apps(&t, &b, true).await.status, 200);
    assert_eq!(set_apps(&t, &a, true).await.status, 409);

    // --- container mode and plain mode: no limit
    for m in [Some("container"), None] {
        mode(m);
        assert_eq!(set_apps(&t, &a, true).await.status, 200);
        assert_eq!(set_apps(&t, &a, false).await.status, 200);
    }

    // --- a server that already has two workspaces with apps when the mode is systemd
    let t = setup();
    // the oldest has the right but no app: it does not take the place of one that runs apps
    let idle = t.workspace("Idle", all_rights()).await;
    let a = t.workspace("Old", all_rights()).await;
    let b = t.workspace("New", all_rights()).await;
    for (ws, app) in [(&a, "one"), (&a, "extra"), (&b, "two")] {
        let r = deploy(&t, ws, app).await;
        assert_eq!(r.status, 200, "{}", r.text());
    }
    let page = bundle(&[("app.toml", STATIC), ("index.html", "hello")]);
    let r = t.api(&b, "PUT", "/v1/apps/page?days=7", page).await;
    assert_eq!(r.status, 200, "{}", r.text());
    mode(Some("systemd"));
    // the newer one: no start (also not by the admin), no deploy, no app moved to it
    let r = t.api(&b, "POST", "/v1/apps/two/restart", vec![]).await;
    assert_eq!(r.json()["status"], "failed", "{}", r.text());
    assert!(!t.st.runner.is_alive("two"));
    let log = log_of(&t.st, "two");
    assert!(log.contains("one workspace only"));
    // the reason is added to the log, the lines of the earlier start stay (ORCH-5027)
    assert!(log.contains("new version starts"), "{log}");
    let r = t
        .adm("POST", "/admin/api/apps/two/restart", Value::Null)
        .await;
    assert_eq!(r.json()["status"], "failed", "{}", r.text());
    // nor by "stay awake", which starts an app that should run and does not
    let r = t
        .adm("PATCH", "/admin/api/apps/two/ops", json!({"awake": true}))
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    std::fs::remove_file(t.st.cfg.log_path("two")).unwrap();
    orch_publish::apps::keep_awake(&t.st).await;
    assert!(!t.st.runner.is_alive("two"));
    assert!(log_of(&t.st, "two").contains("one workspace only"));
    let r = deploy(&t, &b, "three").await;
    assert_eq!(r.status, 403, "{}", r.text());
    assert!(!r.text().contains("Old"), "names no other workspace");
    // (one of several of the older one: both workspaces would have apps afterwards)
    let r = t
        .adm("POST", "/admin/api/apps/one/move", json!({"to": b.0}))
        .await;
    assert_eq!(r.status, 403, "{}", r.text());
    // its files side, its settings and its static app go on
    assert_eq!(set_apps(&t, &b, true).await.status, 200);
    let r = t.api(&b, "POST", "/v1/apps/page/restart", vec![]).await;
    assert_eq!(r.json()["status"], "running", "{}", r.text());
    assert_eq!(deploy(&t, &idle, "four").await.status, 403);
    assert_eq!(set_apps(&t, &idle, false).await.status, 200);
    // the older one is not held by this rule (its start needs systemd, which a test machine may not have)
    let _ = t.api(&a, "POST", "/v1/apps/one/restart", vec![]).await;
    assert!(!log_of(&t.st, "one").contains("one workspace only"));

    // --- a workspace without the right that still owns an app keeps counting until the app is deleted
    assert_eq!(set_apps(&t, &b, false).await.status, 200);
    assert_eq!(set_apps(&t, &a, false).await.status, 200);
    let r = t.api(&b, "DELETE", "/v1/apps/two", vec![]).await;
    assert_eq!(r.status, 204, "{}", r.text());
    assert_eq!(set_apps(&t, &b, true).await.status, 409);
    for app in ["one", "extra"] {
        let r = t
            .api(&a, "DELETE", &format!("/v1/apps/{app}"), vec![])
            .await;
        assert_eq!(r.status, 204, "{}", r.text());
    }
    assert_eq!(set_apps(&t, &b, true).await.status, 200);

    // --- ORCH-5603: the admin hands the apps over. The move is judged by who has apps once it is done.
    mode(None);
    let t = setup();
    let a = t.workspace("Old", all_rights()).await;
    let b = t.workspace("New", all_rights()).await;
    for app in ["one", "extra"] {
        let r = deploy(&t, &a, app).await;
        assert_eq!(r.status, 200, "{}", r.text());
    }
    mode(Some("systemd"));
    let to = format!("/admin/api/apps/one/move?to={}", b.0);
    // one of several: the old workspace would keep apps, so the new one may not get one
    let r = t.adm("GET", &to, Value::Null).await;
    assert_eq!(r.status, 403, "{}", r.text());
    let r = t
        .adm("POST", "/admin/api/apps/extra/move", json!({"to": b.0}))
        .await;
    assert_eq!(r.status, 403, "{}", r.text());
    // its last one: afterwards only the new workspace has apps
    let r = t.api(&a, "DELETE", "/v1/apps/extra", vec![]).await;
    assert_eq!(r.status, 204, "{}", r.text());
    // not while a deploy of the old one still runs: its app would land beside the moved one
    t.st.deploys.lock().unwrap().insert(a.0.clone());
    assert_eq!(t.adm("GET", &to, Value::Null).await.status, 409);
    t.st.deploys.lock().unwrap().remove(&a.0);
    let r = t.adm("GET", &to, Value::Null).await;
    assert_eq!(r.status, 200, "{}", r.text());
    // the dry run moved nothing: the old workspace is still the one with apps
    assert_eq!(deploy(&t, &b, "three").await.status, 403);
    let r = t
        .adm("POST", "/admin/api/apps/one/move", json!({"to": b.0}))
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["to"], b.0);
    // now the new workspace is the one: the old one gets no new app
    assert_eq!(deploy(&t, &a, "four").await.status, 403);

    // --- an older workspace without apps gets none of several either (it would sort first afterwards)
    mode(None);
    let t = setup();
    let b = t.workspace("Older", all_rights()).await;
    let a = t.workspace("Newer", all_rights()).await;
    for app in ["one", "extra"] {
        let r = deploy(&t, &a, app).await;
        assert_eq!(r.status, 200, "{}", r.text());
    }
    mode(Some("systemd"));
    let r = t
        .adm("POST", "/admin/api/apps/one/move", json!({"to": b.0}))
        .await;
    assert_eq!(r.status, 403, "{}", r.text());
    mode(None);
}
