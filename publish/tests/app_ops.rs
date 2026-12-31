//! What the operator sets for one app (ORCH-5269): limits, stay awake, backup and restore (plain processes).
mod common;
use common::*;
use orch_publish::{apps, backup, cli, db};
use serde_json::{json, Value};
use std::time::Duration;

/// Counts its starts, writes a number to its data all the time, and ends when asked to.
const APP: &str = r#"import os, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
D = os.environ["DATA_DIR"]
with open(D + "/starts", "a") as f:
    f.write("x\n")
def tick():
    n = 0
    while True:
        n += 1
        with open(D + "/a", "w") as f: f.write(str(n))
        with open(D + "/b", "w") as f: f.write(str(n))
        time.sleep(0.002)
threading.Thread(target=tick, daemon=True).start()
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/end":
            os._exit(3)
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"hi")
    def log_message(self, *a):
        pass
ThreadingHTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
"#;

async fn deploy(t: &T, ws: &(String, String), name: &str) {
    let toml = py_toml(name, "public = true\nstore = \"json\"");
    let r = t
        .api(
            ws,
            "PUT",
            &format!("/v1/apps/{name}?days=7"),
            bundle(&[("app.toml", &toml), ("main.py", APP)]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
}

async fn ready(idle: u64) -> (T, (String, String)) {
    let t = setup_with(|c| {
        c.idle_secs = idle;
        c.backup_min_free_mb = 0;
    });
    let ws = t.workspace("A", all_rights()).await;
    deploy(&t, &ws, "shop").await;
    (t, ws)
}

async fn set(t: &T, body: Value) -> Resp {
    t.adm("PATCH", "/admin/api/apps/shop/ops", body).await
}

fn row(t: &T) -> Value {
    let a = db::get_app(&t.st.db.lock().unwrap(), "shop")
        .unwrap()
        .unwrap();
    apps::app_json(&t.st, &a)
}

fn data(t: &T, f: &str) -> std::path::PathBuf {
    t.dir.path().join("apps/shop/data").join(f)
}

fn starts(t: &T) -> usize {
    std::fs::read_to_string(data(t, "starts"))
        .unwrap()
        .lines()
        .count()
}

/// The number the app writes, once it is over `over`. It empties the file before each write, so one look now and
/// then finds nothing there: that says nothing about whether the app goes on.
async fn number_over(t: &T, over: i64) -> i64 {
    for _ in 0..500 {
        let n = std::fs::read_to_string(data(t, "a")).unwrap().parse();
        if let Some(n) = n.ok().filter(|n| *n > over) {
            return n;
        }
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
    panic!("the app does not go on: its number stays at {over}");
}

async fn get(t: &T, uri: &str) -> Resp {
    call(&t.public, "GET", uri, &[], vec![]).await
}

#[tokio::test]
async fn only_the_operator_sets_limits_within_bounds_and_a_deploy_keeps_them() {
    let (t, ws) = ready(0).await;
    let r = call(
        &t.admin,
        "PATCH",
        "/admin/api/apps/shop/ops",
        &[],
        b"{}".to_vec(),
    )
    .await;
    assert_eq!(r.status, 401);
    for bad in [
        json!({"memory_mb": 64}),
        json!({"memory_mb": 4096}),
        json!({"cpus": 0.1}),
        json!({"cpus": 8}),
        json!({"memory": 512}),
    ] {
        assert_eq!(set(&t, bad.clone()).await.status, 422, "{bad}");
    }
    assert_eq!(starts(&t), 1);
    let r = set(&t, json!({"memory_mb": 512, "cpus": 1.5})).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["restarted"], true);
    assert_eq!(starts(&t), 2);
    deploy(&t, &ws, "shop").await;
    // the workspace sees them in its own list
    let v = t.api(&ws, "GET", "/v1/apps", vec![]).await.json();
    assert_eq!(v["items"][0]["ops"]["memory_mb"], 512);
    assert_eq!(v["items"][0]["ops"]["cpus"], 1.5);
    // the same values again: no restart
    let n = starts(&t);
    assert_eq!(
        set(&t, json!({"memory_mb": 512})).await.json()["restarted"],
        false
    );
    assert_eq!(starts(&t), n);
}

#[tokio::test]
async fn all_apps_together_stay_under_the_memory_budget() {
    let t = setup_with(|c| c.apps_memory_mb = 1000);
    let ws = t.workspace("A", all_rights()).await;
    deploy(&t, &ws, "shop").await;
    deploy(&t, &ws, "two").await;
    assert_eq!(set(&t, json!({"memory_mb": 600})).await.status, 200);
    let r = t
        .adm(
            "PATCH",
            "/admin/api/apps/two/ops",
            json!({"memory_mb": 500}),
        )
        .await;
    assert_eq!(r.status, 409, "{}", r.text());
    // the app's own old value does not count against it
    assert_eq!(set(&t, json!({"memory_mb": 900})).await.status, 200);
}

#[tokio::test]
async fn an_awake_app_does_not_sleep_and_starts_again_by_itself() {
    let (t, _) = ready(1).await;
    assert_eq!(set(&t, json!({"awake": true})).await.status, 200);
    tokio::time::sleep(Duration::from_millis(1300)).await;
    apps::sleep_sweep(&t.st).await;
    assert_eq!(row(&t)["awake"], true);
    // it ends by itself: started again without any request
    let _ = get(&t, "/a/shop/end").await;
    tokio::time::sleep(Duration::from_millis(200)).await;
    assert!(!t.st.runner.is_alive("shop"));
    apps::keep_awake(&t.st).await;
    assert!(t.st.runner.is_alive("shop"));
    assert_eq!(starts(&t), 2);
    assert_eq!(row(&t)["ops"]["last_end"]["why"], "exit code 3");
    // again at once: it waits for the pause, and shows as failed meanwhile
    let _ = get(&t, "/a/shop/end").await;
    tokio::time::sleep(Duration::from_millis(200)).await;
    apps::keep_awake(&t.st).await;
    assert_eq!(starts(&t), 2);
    assert_eq!(row(&t)["status"], "failed");
    // stopped by a person: stays stopped
    t.st.care.starts.lock().unwrap().clear();
    t.adm("POST", "/admin/api/apps/shop/stop", Value::Null)
        .await;
    apps::keep_awake(&t.st).await;
    assert!(!t.st.runner.is_alive("shop"));
}

#[tokio::test]
async fn an_awake_app_starts_with_the_server_and_off_lets_it_sleep() {
    let (t, _) = ready(1).await;
    set(&t, json!({"awake": true})).await;
    t.st.runner.stop("shop").await;
    apps::resume_all(&t.st).await;
    apps::keep_awake(&t.st).await;
    assert!(t.st.runner.is_alive("shop"));
    set(&t, json!({"awake": false})).await;
    tokio::time::sleep(Duration::from_millis(1300)).await;
    apps::sleep_sweep(&t.st).await;
    assert_eq!(row(&t)["awake"], false);
}

#[tokio::test]
async fn an_app_in_care_never_expires() {
    for on in [json!({"awake": true}), json!({"backup": true})] {
        let (t, ws) = ready(0).await;
        t.st.db
            .lock()
            .unwrap()
            .execute("UPDATE apps SET expires_at='2020-01-01T00:00:00Z'", [])
            .unwrap();
        assert_eq!(get(&t, "/a/shop/").await.status, 410);
        assert_eq!(set(&t, on).await.status, 200);
        assert_eq!(get(&t, "/a/shop/").await.status, 200);
        orch_publish::sweep::sweep(&t.st).await;
        assert!(data(&t, "starts").exists());
        // a deploy sets a new end date behind it; off again, a date long past never comes back
        t.st.db
            .lock()
            .unwrap()
            .execute("UPDATE apps SET expires_at='2020-01-01T00:00:00Z'", [])
            .unwrap();
        let r = set(&t, json!({"awake": false, "backup": false})).await;
        assert_eq!(r.status, 200);
        orch_publish::sweep::sweep(&t.st).await;
        assert_eq!(get(&t, "/a/shop/").await.status, 200);
        // its workspace may still delete it
        let r = t.api(&ws, "DELETE", "/v1/apps/shop", vec![]).await;
        assert_eq!(r.status, 204);
        let left: i64 =
            t.st.db
                .lock()
                .unwrap()
                .query_row("SELECT COUNT(*) FROM app_ops", [], |r| r.get(0))
                .unwrap();
        assert_eq!(left, 0, "an app of the same name later starts without them");
    }
}

#[tokio::test]
async fn backup_is_one_moment_and_restore_brings_it_back() {
    let (t, _) = ready(0).await;
    std::fs::write(data(&t, "order"), "paid").unwrap();
    std::fs::create_dir(data(&t, "pdf")).unwrap();
    std::fs::write(data(&t, "pdf/1"), vec![7u8; 3 << 20]).unwrap();
    let r = t
        .adm("POST", "/admin/api/apps/shop/backups", Value::Null)
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let id = r.json()["id"].as_str().unwrap().to_string();
    // the app goes on after it was held still
    let was = number_over(&t, 0).await;
    number_over(&t, was).await;
    assert_eq!(get(&t, "/a/shop/").await.status, 200);

    std::fs::write(data(&t, "order"), "broken").unwrap();
    std::fs::remove_file(data(&t, "pdf/1")).unwrap();
    std::fs::write(data(&t, "later"), "x").unwrap();
    let restore = "/admin/api/apps/shop/restore";
    let r = t.adm("POST", restore, json!({"id": id})).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["status"], "stopped");
    assert_eq!(std::fs::read_to_string(data(&t, "order")).unwrap(), "paid");
    assert_eq!(
        std::fs::read(data(&t, "pdf/1")).unwrap(),
        vec![7u8; 3 << 20]
    );
    assert!(!data(&t, "later").exists());
    // a and b are written one after the other: one moment means at most one apart
    let n = |f| {
        std::fs::read_to_string(data(&t, f))
            .unwrap()
            .parse::<i64>()
            .unwrap_or(-1)
    };
    let (a, b) = (n("a"), n("b"));
    assert!(a < 0 || b < 0 || (a - b).abs() <= 1, "{a} {b}");
    let kept = std::path::PathBuf::from(r.json()["kept"].as_str().unwrap());
    // a week old: the daily look takes it away, not before
    backup::tick(&t.st).await;
    assert!(kept.exists());
    let old = t
        .dir
        .path()
        .join("apps/shop/data.before-restore-20260101-abcd");
    std::fs::create_dir(&old).unwrap();
    backup::tick(&t.st).await;
    assert!(!old.exists());
    assert_eq!(
        std::fs::read_to_string(kept.join("order")).unwrap(),
        "broken"
    );
    // the group can write everything: the app runs as another user
    use std::os::unix::fs::PermissionsExt;
    let mode = |p| std::fs::metadata(data(&t, p)).unwrap().permissions().mode() & 0o7777;
    assert_eq!(mode("pdf"), 0o2770);
    assert_eq!(mode("order") & 0o660, 0o660);
    let r = t
        .adm("POST", restore, json!({"id": id, "start": true}))
        .await;
    assert_eq!(r.json()["status"], "running", "{}", r.text());
    assert_eq!(get(&t, "/a/shop/").await.status, 200);
    // nothing half done is left
    let work = t.dir.path().join("backups/.work");
    assert_eq!(std::fs::read_dir(work).unwrap().count(), 0);
}

#[tokio::test]
async fn backups_belong_to_the_workspace_not_only_to_the_name() {
    let (t, ws) = ready(0).await;
    std::fs::write(data(&t, "order"), "of A").unwrap();
    let made = |t: &T| {
        let b = db::backups(&t.st.db.lock().unwrap(), Some("shop")).unwrap();
        b.into_iter().map(|b| b.workspace).collect::<Vec<_>>()
    };
    let r = t
        .adm("POST", "/admin/api/apps/shop/backups", Value::Null)
        .await;
    let id = r.json()["id"].as_str().unwrap().to_string();
    // a move takes them along
    let b = t.workspace("B", all_rights()).await;
    let to = |w: &str| json!({ "to": w });
    t.adm("POST", "/admin/api/apps/shop/move", to(&b.0)).await;
    assert_eq!(made(&t), [b.0.as_str()]);
    t.adm("POST", "/admin/api/apps/shop/move", to(&ws.0)).await;
    // the name goes to another workspace after a delete
    t.api(&ws, "DELETE", "/v1/apps/shop", vec![]).await;
    deploy(&t, &b, "shop").await;
    assert_eq!(row(&t)["ops"]["backup"]["last_at"], Value::Null);
    let restore = "/admin/api/apps/shop/restore";
    let r = t.adm("POST", restore, json!({"id": id})).await;
    assert_eq!(r.status, 409, "{}", r.text());
    assert!(!data(&t, "order").exists());
    // and gets its own first backup at once
    set(&t, json!({"backup": true})).await;
    backup::tick(&t.st).await;
    // both may be of the same second: the order does not matter here
    let (mut got, mut want) = (made(&t), vec![b.0.clone(), ws.0.clone()]);
    got.sort();
    want.sort();
    assert_eq!(got, want);
    let r = t
        .adm("POST", restore, json!({"id": id, "other_workspace": true}))
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(std::fs::read_to_string(data(&t, "order")).unwrap(), "of A");
}

#[tokio::test]
async fn a_bad_backup_file_changes_nothing() {
    let (t, _) = ready(0).await;
    let r = t
        .adm("POST", "/admin/api/apps/shop/backups", Value::Null)
        .await;
    let id = r.json()["id"].as_str().unwrap().to_string();
    let f = t.dir.path().join(format!("backups/shop/{id}.orchbackup"));
    let b = std::fs::read(&f).unwrap();
    std::fs::write(&f, &b[..b.len() - 9]).unwrap();
    for body in [
        json!({"id": id}),
        json!({"file": f}),
        json!({"file": "/etc/hosts"}),
        json!({"id": "nope"}),
        json!({}),
    ] {
        let r = t
            .adm("POST", "/admin/api/apps/shop/restore", body.clone())
            .await;
        assert!(
            r.status.is_client_error() || r.status.is_server_error(),
            "{body}"
        );
        assert!(t.st.runner.is_alive("shop"), "{body}");
    }
    assert_eq!(starts(&t), 1);
    // whole again, as a file: works (a new server gets it this way)
    std::fs::write(&f, &b).unwrap();
    let r = t
        .adm("POST", "/admin/api/apps/shop/restore", json!({"file": f}))
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
}

#[tokio::test]
async fn backups_come_daily_keep_seven_and_outlive_the_app() {
    let (t, ws) = ready(0).await;
    let list = || db::backups(&t.st.db.lock().unwrap(), Some("shop")).unwrap();
    backup::tick(&t.st).await;
    assert_eq!(list().len(), 0, "only when it is on");
    set(&t, json!({"backup": true})).await;
    backup::tick(&t.st).await;
    backup::tick(&t.st).await;
    assert_eq!(list().len(), 1);
    // eight older ones: the oldest go, with their files
    let one = list().remove(0);
    let dir = t.dir.path().join("backups/shop");
    for i in 1..=8 {
        let mut b = one.clone();
        b.id = format!("old-{i}");
        b.created_at = format!("2026-01-0{i}T00:00:00Z");
        std::fs::write(dir.join(format!("old-{i}.orchbackup")), "x").unwrap();
        db::put_backup(&t.st.db.lock().unwrap(), &b).unwrap();
    }
    backup::tick(&t.st).await;
    assert_eq!(list().len(), 7);
    assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 7);
    // the app goes: young backups stay, those over 30 days go
    t.api(&ws, "DELETE", "/v1/apps/shop", vec![]).await;
    backup::tick(&t.st).await;
    assert_eq!(list(), vec![one]);
    let r = t
        .adm("GET", "/admin/api/apps/shop/backups", Value::Null)
        .await;
    assert_eq!(r.json()["items"].as_array().unwrap().len(), 1);
    // restoring the deleted app says what to do first (ORCH-6741)
    let r = t
        .adm("POST", "/admin/api/apps/shop/restore", json!({"id": "x"}))
        .await;
    assert_eq!(r.status, 404, "{}", r.text());
    assert!(r.text().contains("Deploy it first"), "{}", r.text());
}

#[tokio::test]
async fn a_failed_backup_shows_and_leaves_the_app_running() {
    let t = setup_with(|c| c.backup_min_free_mb = 1 << 40);
    let ws = t.workspace("A", all_rights()).await;
    deploy(&t, &ws, "shop").await;
    set(&t, json!({"backup": true})).await;
    backup::tick(&t.st).await;
    let o = row(&t)["ops"].clone();
    assert!(
        o["backup"]["error"].as_str().unwrap().contains("free disk"),
        "{o}"
    );
    assert!(t.st.runner.is_alive("shop"));
    // two days without a good one: late
    assert_eq!(o["backup"]["late"], false);
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE app_ops SET backup_since='2020-01-01T00:00:00Z'", [])
        .unwrap();
    assert_eq!(row(&t)["ops"]["backup"]["late"], true);
    let text = cli::ops_text("shop", &row(&t)["ops"]);
    assert!(
        text.contains("LATE") && text.contains("free disk"),
        "{text}"
    );
}

#[test]
fn command_line() {
    let p = |a: &[&str]| cli::parse(&a.iter().map(|s| s.to_string()).collect::<Vec<_>>());
    let what = |a: &[&str]| match p(a).unwrap() {
        cli::Cmd::Admin(a) => a.what,
        c => panic!("{c:?}"),
    };
    assert_eq!(
        what(&[
            "admin", "apps", "set", "shop", "--memory", "512MB", "--cpus", "1", "--awake", "on",
            "--backup", "off"
        ]),
        cli::AdminWhat::AppsSet {
            name: "shop".into(),
            change: json!({"memory_mb": 512, "cpus": 1.0, "awake": true, "backup": false})
        }
    );
    assert_eq!(
        what(&["admin", "apps", "restore", "shop", "x1", "--start"]),
        cli::AdminWhat::AppsRestore {
            name: "shop".into(),
            body: json!({"id": "x1", "start": true})
        }
    );
    for bad in [
        &["admin", "apps", "set", "shop", "--memory", "512"][..],
        &["admin", "apps", "set", "shop", "--awake", "yes"],
        &["admin", "apps", "set", "shop", "--start"],
        &["admin", "apps", "set", "shop", "--dry-run"],
        &["admin", "apps", "restore", "shop"],
        &["admin", "apps", "restore", "shop", "x", "--file", "/y"],
        &["admin", "workspaces", "list", "--memory", "512MB"],
    ] {
        assert!(p(bad).is_err(), "{bad:?}");
    }
}
