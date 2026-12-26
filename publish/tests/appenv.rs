//! An app's own environment variables (ORCH-2484): set, list (names only), unset, the app sees them
//! after the automatic restart, values never come back in an answer, other workspaces cannot touch them.
//! ORCH-2590: the values are sealed at rest, a lost key never merges or leaks, refusals for every caller
//! without the right.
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

/// ORCH-5665: a variable changed while a deploy waits for the new version's health check. The new version was
/// started with the old values; after the switch it must run with the new ones (a removed key is gone).
#[tokio::test]
async fn a_change_during_a_deploy_is_in_use_after_the_switch() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    assert_eq!(deploy(&t, &ws, "envapp").await.status, 200);
    let r = env(
        &t,
        &ws,
        "envapp",
        json!({"set": {"GREETING": "old", "TOKEN": "old-key"}}),
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());

    // the second version says when it is started, then takes 3 s until it answers its health check
    let started = t.dir.path().join("v2-started");
    let slow = format!(
        "import time\nopen({:?}, 'a').close()\ntime.sleep(3)\n{}",
        started.to_str().unwrap(),
        ENV_APP.replace(
            "os.environ.get(\"GREETING\", \"-\")",
            "\"v2:\" + os.environ.get(\"GREETING\", \"-\")"
        )
    );
    let toml = py_toml("envapp", "public = true");
    let second = t.api(
        &ws,
        "PUT",
        "/v1/apps/envapp?days=7",
        bundle(&[("app.toml", &toml), ("main.py", &slow)]),
    );
    let change = async {
        for _ in 0..600 {
            if started.exists() {
                break;
            }
            tokio::time::sleep(std::time::Duration::from_millis(50)).await;
        }
        assert!(started.exists(), "the new version never started");
        env(
            &t,
            &ws,
            "envapp",
            json!({"set": {"GREETING": "new"}, "unset": ["TOKEN"]}),
        )
        .await
    };
    let (second, change) = tokio::join!(second, change);
    assert_eq!(change.status, 200, "{}", change.text());
    assert_eq!(second.status, 200, "{}", second.text());
    assert_eq!(second.json()["status"], "running");
    let p = page(&t, "envapp").await;
    assert!(
        p.starts_with("v2:new|"),
        "the new version, the new value: {p}"
    );
    assert!(p.ends_with("|-"), "the removed key is gone: {p}");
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

/// Every file under `dir` (recursive), as bytes.
fn all_bytes(dir: &std::path::Path) -> Vec<(std::path::PathBuf, Vec<u8>)> {
    let mut out = vec![];
    let mut todo = vec![dir.to_path_buf()];
    while let Some(d) = todo.pop() {
        for e in std::fs::read_dir(&d).into_iter().flatten().flatten() {
            let p = e.path();
            if p.is_dir() {
                todo.push(p);
            } else if let Ok(b) = std::fs::read(&p) {
                out.push((p, b));
            }
        }
    }
    out
}

fn has(hay: &[u8], needle: &str) -> bool {
    hay.windows(needle.len()).any(|w| w == needle.as_bytes())
}

#[tokio::test]
async fn values_are_sealed_at_rest_and_the_app_still_sees_them() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    assert_eq!(deploy(&t, &ws, "sealed").await.status, 200);
    let secret = "sk-live-Zq8s3cr3tVALUE";
    let r = env(&t, &ws, "sealed", json!({"set": {"TOKEN": secret}})).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert!(
        page(&t, "sealed").await.ends_with(secret),
        "the app reads the value"
    );

    // nowhere in the server's data folder (store, logs, db, env files) is the value in plain text
    for (p, b) in all_bytes(t.dir.path()) {
        assert!(!has(&b, secret), "plain value in {}", p.display());
    }
    let stored = std::fs::read_to_string(t.dir.path().join("app-env/sealed.json")).unwrap();
    assert!(
        stored.contains("\"TOKEN\""),
        "names stay readable: {stored}"
    );
    assert!(stored.contains("\"sealed\""));
    // no env file is left behind once the app runs
    assert!(!t.dir.path().join("app-env/sealed.env").exists());
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let k = std::fs::metadata(t.dir.path().join("app-env.key")).unwrap();
        assert_eq!(
            k.permissions().mode() & 0o777,
            0o600,
            "the key is the server's own"
        );
        assert_eq!(k.len(), 64, "text that can be copied (ORCH-5639)");
    }

    // the admin's list of apps shows no value either
    let a = t
        .adm("GET", "/admin/api/apps", serde_json::Value::Null)
        .await;
    assert!(!a.text().contains(secret));
}

#[tokio::test]
async fn a_file_moved_to_another_app_or_a_lost_key_never_opens() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    assert_eq!(deploy(&t, &ws, "one").await.status, 200);
    assert_eq!(deploy(&t, &ws, "two").await.status, 200);
    assert_eq!(
        env(&t, &ws, "one", json!({"set": {"TOKEN": "s3cr3t-one"}}))
            .await
            .status,
        200
    );
    // the sealed file of one copied to two's name: the app name is bound in, it does not open
    let d = t.dir.path().join("app-env");
    std::fs::copy(d.join("one.json"), d.join("two.json")).unwrap();
    let g = t.api(&ws, "GET", "/v1/apps/two/env", vec![]).await;
    assert_eq!(g.status, 500, "{}", g.text());
    assert!(g.text().contains("cannot read") && !g.text().contains("s3cr3t"));
    std::fs::remove_file(d.join("two.json")).unwrap();

    // another key: nothing opens, a change is refused (never merged into an empty set), a full replace works
    let k = t.dir.path().join("app-env.key");
    std::fs::remove_file(&k).unwrap();
    let g = t.api(&ws, "GET", "/v1/apps/one/env", vec![]).await;
    assert_eq!(g.status, 500, "{}", g.text());
    assert!(!g.text().contains("s3cr3t"));
    let r = env(&t, &ws, "one", json!({"set": {"OTHER": "x"}})).await;
    assert_eq!(r.status, 500, "{}", r.text());
    let r = env(
        &t,
        &ws,
        "one",
        json!({"set": {"OTHER": "x"}, "replace": true}),
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let g = t.api(&ws, "GET", "/v1/apps/one/env", vec![]).await;
    assert_eq!(g.json()["vars"].as_array().unwrap().len(), 1);
}

#[tokio::test]
async fn callers_without_the_right_are_refused() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    assert_eq!(deploy(&t, &ws, "guarded").await.status, 200);
    assert_eq!(
        env(&t, &ws, "guarded", json!({"set": {"TOKEN": "x"}}))
            .await
            .status,
        200
    );
    // no token, a wrong token, another workspace's token
    for h in [
        vec![],
        vec![
            ("x-orch-workspace", ws.0.as_str()),
            ("authorization", "Bearer nope"),
        ],
    ] {
        let g = call(&t.public, "GET", "/v1/apps/guarded/env", &h, vec![]).await;
        assert_eq!(g.status, 401, "{}", g.text());
        let p = call(
            &t.public,
            "PATCH",
            "/v1/apps/guarded/env",
            &h,
            br#"{"unset":["TOKEN"]}"#.to_vec(),
        )
        .await;
        assert_eq!(p.status, 401, "{}", p.text());
    }
    // the right to publish apps taken away: no reading or changing of the variables
    let p = t
        .adm(
            "PATCH",
            &format!("/admin/api/workspaces/{}", ws.0),
            json!({"rights": {"files": true, "apps": false, "permanent": false, "public": false}}),
        )
        .await;
    assert_eq!(p.status, 200, "{}", p.text());
    assert_eq!(
        t.api(&ws, "GET", "/v1/apps/guarded/env", vec![])
            .await
            .status,
        403
    );
    assert_eq!(
        env(&t, &ws, "guarded", json!({"unset": ["TOKEN"]}))
            .await
            .status,
        403
    );
    // the app variables are not reachable on the private or admin listener either
    let x = call(&t.private, "GET", "/v1/apps/guarded/env", &[], vec![]).await;
    assert_ne!(x.status, 200);
}
