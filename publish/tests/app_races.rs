//! ORCH-5027: a stop, a settings change, a delete or a visitor who leaves while an app starts, and the app's log.
mod common;
use common::*;
use orch_publish::{apps, db};
use serde_json::json;
use std::time::Duration;

type Ws = (String, String);

/// Prints `SAY`, waits `DELAY` seconds, then answers every request with its variable COLOR.
const APP: &str = r#"import os, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.stdout.buffer.write(b"SAY \xff\n")
sys.stdout.flush()
with open(os.environ["DATA_DIR"] + "/starts", "a") as f:
    f.write("x\n")
time.sleep(DELAY)
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = os.environ.get("COLOR", "none").encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
"#;

fn src(say: &str, delay: &str) -> String {
    APP.replace("SAY", say).replace("DELAY", delay)
}

async fn put(t: &T, ws: &Ws, main: &str) -> Resp {
    let toml = py_toml("demo", "public = true\nstore = \"json\"");
    let b = bundle(&[("app.toml", &toml), ("main.py", main)]);
    t.api(ws, "PUT", "/v1/apps/demo?days=7", b).await
}

/// Starts a request in a task of its own.
fn spawn_put(t: &T, ws: &Ws, main: String) -> tokio::task::JoinHandle<Resp> {
    let toml = py_toml("demo", "public = true\nstore = \"json\"");
    let b = bundle(&[("app.toml", &toml), ("main.py", &main)]);
    let (router, id, auth) = (t.public.clone(), ws.0.clone(), format!("Bearer {}", ws.1));
    tokio::spawn(async move {
        let h = [
            ("x-orch-workspace", id.as_str()),
            ("authorization", auth.as_str()),
        ];
        call(&router, "PUT", "/v1/apps/demo?days=7", &h, b).await
    })
}

fn starts(t: &T) -> usize {
    std::fs::read_to_string(t.dir.path().join("apps/demo/data/starts"))
        .map_or(0, |s| s.lines().count())
}

/// Waits until the app was started `n` times (the last one may still be on its way up).
async fn started(t: &T, n: usize) {
    for _ in 0..200 {
        if starts(t) >= n {
            return;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    panic!("start {n} never came");
}

fn status(t: &T) -> String {
    let a = db::get_app(&t.st.db.lock().unwrap(), "demo")
        .unwrap()
        .unwrap();
    apps::status_of(&t.st, &a).to_string()
}

fn log(t: &T) -> String {
    String::from_utf8_lossy(&std::fs::read(t.st.cfg.log_path("demo")).unwrap()).into_owned()
}

async fn get(t: &T) -> Resp {
    call(&t.public, "GET", "/a/demo/", &[], vec![]).await
}

#[tokio::test]
async fn a_stop_during_a_deploy_stays_stopped() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    assert_eq!(put(&t, &ws, &src("one", "0")).await.status, 200);

    // the second round stops an app that is stopped already: the deploy would start it, the stop still counts
    for n in [2, 3] {
        let d = spawn_put(&t, &ws, src("two", "2"));
        started(&t, n).await;
        let s = t.api(&ws, "POST", "/v1/apps/demo/stop", vec![]).await;
        assert_eq!(s.json()["status"], "stopped");
        let d = d.await.unwrap();
        assert_eq!(d.status, 409, "{}", d.text());
        assert!(d.text().contains("stays stopped"), "{}", d.text());
        assert_eq!(status(&t), "stopped");
        assert!(t.st.runner.used_ports().is_empty(), "a process is left");
        assert_eq!(get(&t).await.status, 503);
    }

    // an older stop does not count: a deploy of a stopped app starts it, as before
    let r = put(&t, &ws, &src("three", "0")).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(status(&t), "running");

    // stopped and started again while the deploy ran: the newest wish is "running"
    let d = spawn_put(&t, &ws, src("four", "2"));
    started(&t, 5).await;
    for what in ["stop", "restart"] {
        let uri = format!("/v1/apps/demo/{what}");
        assert_eq!(t.api(&ws, "POST", &uri, vec![]).await.status, 200);
    }
    let d = d.await.unwrap();
    assert_eq!(d.status, 200, "{}", d.text());
    assert_eq!(status(&t), "running");
}

#[tokio::test]
async fn variables_changed_during_a_deploy_are_not_lost() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    assert_eq!(put(&t, &ws, &src("one", "0")).await.status, 200);
    let d = spawn_put(&t, &ws, src("two", "2"));
    started(&t, 2).await;
    let body = json!({"set": {"COLOR": "green"}}).to_string().into_bytes();
    let r = t.api(&ws, "PATCH", "/v1/apps/demo/env", body).await;
    assert_eq!(r.status, 200, "{}", r.text());
    let d = d.await.unwrap();
    // the new version is live and restarted once, with the new value (ORCH-5665)
    assert_eq!(d.status, 200, "{}", d.text());
    assert_eq!(d.json()["status"], "running");
    assert_eq!(
        starts(&t),
        4,
        "old, new, old with the new value, new with it"
    );
    assert_eq!(get(&t).await.text(), "green");
    // and a deploy after it keeps the value
    assert_eq!(put(&t, &ws, &src("two", "0")).await.status, 200);
    assert_eq!(get(&t).await.text(), "green");
}

#[tokio::test]
async fn a_deploy_keeps_the_log_of_the_running_app() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    assert_eq!(put(&t, &ws, &src("line of one", "0")).await.status, 200);

    // a failed deploy: the answer shows what the new version wrote (one odd byte does not hide it), not the old one
    let broken = "import sys\nsys.stdout.buffer.write(b'broken \\xff here\\n')\nsys.exit(3)\n";
    let r = put(&t, &ws, broken).await;
    assert_eq!(r.status, 422, "{}", r.text());
    let out = r.json()["output"].as_str().unwrap().to_string();
    assert!(
        out.contains("exit code 3") && out.contains("broken"),
        "{out}"
    );
    assert!(!out.contains("wrote nothing"), "{out}");
    assert!(!out.contains("line of one"), "{out}");
    assert!(log(&t).contains("line of one"), "{}", log(&t));

    assert_eq!(put(&t, &ws, &src("line of two", "0")).await.status, 200);
    let l = log(&t);
    let at = |s: &str| l.find(s).unwrap_or_else(|| panic!("no {s:?} in {l}"));
    assert!(at("line of one") < at("broken") && at("broken") < at("line of two"));

    // a delete still removes it
    let r = t.api(&ws, "DELETE", "/v1/apps/demo", vec![]).await;
    assert_eq!(r.status, 204);
    assert!(!t.st.cfg.log_path("demo").exists());
}

async fn asleep(t: &T, ws: &Ws, delay: &str) {
    assert_eq!(put(t, ws, &src("nap", delay)).await.status, 200);
    tokio::time::sleep(Duration::from_millis(1300)).await;
    apps::sleep_sweep(&t.st).await;
    assert!(apps::is_sleeping(&t.st, "demo"));
}

/// A visitor who goes away while the app wakes.
async fn visit_and_leave(t: &T, start: usize) {
    let r = t.public.clone();
    let v = tokio::spawn(async move { call(&r, "GET", "/a/demo/", &[], vec![]).await });
    started(t, start).await;
    v.abort();
    let _ = v.await;
}

#[tokio::test]
async fn a_wake_whose_visitor_left_leaves_no_stray_process() {
    let t = setup_with(|c| c.idle_secs = 1);
    let ws = t.workspace("A", all_rights()).await;
    asleep(&t, &ws, "1").await;
    visit_and_leave(&t, 2).await;
    for _ in 0..100 {
        if !apps::is_sleeping(&t.st, "demo") {
            break;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    assert!(!t.st.runner.is_alive("demo~wake"));
    assert!(t.st.runner.is_alive("demo"), "the wake was not finished");
    assert_eq!(get(&t).await.status, 200);
    assert_eq!(starts(&t), 2, "the next visitor started it again");
}

#[tokio::test]
async fn stop_and_delete_end_a_wake_under_way() {
    let t = setup_with(|c| c.idle_secs = 1);
    let ws = t.workspace("A", all_rights()).await;
    asleep(&t, &ws, "2").await;
    visit_and_leave(&t, 2).await;
    let r = t.api(&ws, "POST", "/v1/apps/demo/stop", vec![]).await;
    assert_eq!(r.status, 200);
    assert!(t.st.runner.used_ports().is_empty(), "stop left a process");

    asleep(&t, &ws, "2").await;
    let r = t.public.clone();
    let v = tokio::spawn(async move { call(&r, "GET", "/a/demo/", &[], vec![]).await });
    started(&t, 4).await;
    let r = t.api(&ws, "DELETE", "/v1/apps/demo", vec![]).await;
    assert_eq!(r.status, 204);
    assert!(t.st.runner.used_ports().is_empty(), "delete left a process");
    // the visitor who waited is told the app is gone, and nothing of it comes back
    assert_eq!(v.await.unwrap().status, 404);
    assert!(!t.st.cfg.log_path("demo").exists());
    assert!(!t.st.cfg.app_root("demo").exists());
    assert!(t.st.sleep.cooldown.lock().unwrap().is_empty());
}

#[tokio::test]
async fn a_stop_while_the_server_starts_its_apps_counts() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    // the newest app is started first, so the slow one is deployed last
    assert_eq!(put(&t, &ws, &src("one", "0")).await.status, 200);
    let first = py_toml("a-slow", "public = true\nstore = \"json\"");
    let main = src("slow", "2");
    let b = bundle(&[("app.toml", &first), ("main.py", &main)]);
    let r = t.api(&ws, "PUT", "/v1/apps/a-slow", b).await;
    assert_eq!(r.status, 200, "{}", r.text());
    // the server goes down and comes back: no app runs, both rows say "running"
    t.st.runner.stop("a-slow").await;
    t.st.runner.stop("demo").await;
    let st = t.st.clone();
    let up = tokio::spawn(async move { apps::resume_all(&st).await });
    while !t.st.runner.is_alive("a-slow") {
        assert!(
            !t.st.runner.is_alive("demo"),
            "the slow app must come first"
        );
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let r = t.api(&ws, "POST", "/v1/apps/demo/stop", vec![]).await;
    assert_eq!(r.json()["status"], "stopped");
    up.await.unwrap();
    assert_eq!(status(&t), "stopped");
    assert!(t.st.runner.is_alive("a-slow"));
    assert!(!t.st.runner.is_alive("demo"));
}
