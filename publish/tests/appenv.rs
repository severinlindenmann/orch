//! An app's own environment variables (ORCH-2484): set, list (names only), unset, the app sees them
//! after the automatic restart, values never come back in an answer, other workspaces cannot touch them.
mod common;
use common::*;
use serde_json::json;

const ENV_APP: &str = r#"import os
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = ("health" if self.path == "/health" else
                os.environ.get("GREETING", "-") + "|" + os.environ.get("PORT", "") + "|" + os.environ.get("TOKEN", "-")).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
HTTPServer((os.environ["HOST"], int(os.environ["PORT"])), H).serve_forever()
"#;

async fn deploy(t: &T, ws: &(String, String), name: &str) -> Resp {
    let toml = py_toml(name, "public = true");
    t.api(
        ws,
        "PUT",
        &format!("/v1/apps/{name}?days=7"),
        bundle(&[("app.toml", &toml), ("main.py", ENV_APP)]),
    )
    .await
}

async fn env(t: &T, ws: &(String, String), name: &str, body: serde_json::Value) -> Resp {
    t.api(
        ws,
        "PATCH",
        &format!("/v1/apps/{name}/env"),
        serde_json::to_vec(&body).unwrap(),
    )
    .await
}

async fn page(t: &T, name: &str) -> String {
    call(&t.public, "GET", &format!("/a/{name}/x"), &[], vec![])
        .await
        .text()
}

#[tokio::test]
async fn set_list_unset_and_the_app_sees_them() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let r = deploy(&t, &ws, "envapp").await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert!(page(&t, "envapp").await.starts_with("-|"));

    let secret = "tok-\"$`\\-s3cr3t #x line2";
    let r = env(
        &t,
        &ws,
        "envapp",
        json!({"set": {"GREETING": "hallo", "TOKEN": secret}}),
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert!(!r.text().contains("s3cr3t"), "no value in the answer");
    assert!(!r.text().contains("hallo"));
    assert_eq!(r.json()["status"], "running");
    let names: Vec<_> = r.json()["vars"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v["name"].as_str().unwrap().to_string())
        .collect();
    assert_eq!(names, ["GREETING", "TOKEN"]);
    let p = page(&t, "envapp").await;
    let port = p.split('|').nth(1).unwrap().to_string();
    assert!(port.parse::<u16>().is_ok(), "orch's own PORT stays: {p}");
    assert_eq!(p, format!("hallo|{port}|{secret}"));

    let g = t.api(&ws, "GET", "/v1/apps/envapp/env", vec![]).await;
    assert_eq!(g.status, 200);
    assert!(!g.text().contains("s3cr3t") && !g.text().contains("hallo"));
    assert_eq!(g.json()["vars"].as_array().unwrap().len(), 2);

    // a refusal changes nothing and never quotes a value
    let r = env(
        &t,
        &ws,
        "envapp",
        json!({"set": {"OK": "x", "PORT": "s3cr3t"}}),
    )
    .await;
    assert_eq!(r.status, 422, "{}", r.text());
    assert!(!r.text().contains("s3cr3t"));
    let r = env(&t, &ws, "envapp", json!({"set": {"PEM": "l1-s3cr3t\nl2"}})).await;
    assert_eq!(r.status, 422);
    assert!(r.text().contains("PEM") && !r.text().contains("s3cr3t"));
    let r = env(&t, &ws, "envapp", json!({"set": {"A": 1}})).await;
    assert_eq!(r.status, 422);
    assert_eq!(
        t.api(&ws, "GET", "/v1/apps/envapp/env", vec![])
            .await
            .json()["vars"]
            .as_array()
            .unwrap()
            .len(),
        2
    );

    // unset
    let r = env(&t, &ws, "envapp", json!({"unset": ["GREETING"]})).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert!(page(&t, "envapp").await.starts_with("-|"));

    // a re-upload keeps them
    assert_eq!(deploy(&t, &ws, "envapp").await.status, 200);
    assert!(page(&t, "envapp").await.ends_with("line2"));

    // the values are kept private on disk
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let m = std::fs::metadata(t.dir.path().join("app-env/envapp.json")).unwrap();
        assert_eq!(m.permissions().mode() & 0o777, 0o600);
        let log = std::fs::read_to_string(t.dir.path().join("logs/envapp.log")).unwrap_or_default();
        assert!(!log.contains("s3cr3t"));
    }

    // delete forgets them; a new app with the same name starts empty
    assert_eq!(
        t.api(&ws, "DELETE", "/v1/apps/envapp", vec![]).await.status,
        204
    );
    assert!(!t.dir.path().join("app-env/envapp.json").exists());
    assert_eq!(deploy(&t, &ws, "envapp").await.status, 200);
    assert!(page(&t, "envapp").await.ends_with("|-"));
}

#[tokio::test]
async fn another_workspace_cannot_see_or_change_them() {
    let t = setup();
    let a = t.workspace("A", all_rights()).await;
    let b = t.workspace("B", all_rights()).await;
    assert_eq!(deploy(&t, &a, "mine").await.status, 200);
    assert_eq!(
        env(&t, &a, "mine", json!({"set": {"TOKEN": "x"}}))
            .await
            .status,
        200
    );
    assert_eq!(
        t.api(&b, "GET", "/v1/apps/mine/env", vec![]).await.status,
        404
    );
    assert_eq!(
        env(&t, &b, "mine", json!({"unset": ["TOKEN"]}))
            .await
            .status,
        404
    );
    assert_eq!(
        env(&t, &a, "nope", json!({"set": {"TOKEN": "x"}}))
            .await
            .status,
        404
    );
}

#[tokio::test]
async fn a_stopped_app_stays_stopped() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    assert_eq!(deploy(&t, &ws, "quiet").await.status, 200);
    t.api(&ws, "POST", "/v1/apps/quiet/stop", vec![]).await;
    let r = env(&t, &ws, "quiet", json!({"set": {"TOKEN": "x"}})).await;
    assert_eq!(r.json()["status"], "stopped");
    let s = t.api(&ws, "POST", "/v1/apps/quiet/restart", vec![]).await;
    assert_eq!(s.json()["status"], "running");
    assert!(page(&t, "quiet").await.ends_with("|x"));
}
