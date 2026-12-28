//! Real-engine test (Kiri / Docker Engine). Ignored by default; run on a machine with the engine, one at a time (they
//! count each other's containers): `cargo test --test container -- --ignored --test-threads=1`. Another engine than
//! Kiri: `ORCH_PUBLISH_ENGINE_SOCKET=/var/run/docker.sock`. The ci nightly runs them (real-parts.yml, ORCH-5030).
mod common;
use common::*;

const PY: &str = r#"import os
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = ("hello " + os.environ["BASE_PATH"] + " " + os.environ["HOST"]).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
HTTPServer((os.environ["HOST"], int(os.environ["PORT"])), H).serve_forever()
"#;

const DOCKERFILE: &str =
    "FROM python:3.12-slim\nWORKDIR /srv\nCOPY main.py .\nCMD [\"python\", \"main.py\"]\n";

/// Removes this test process's app containers when a test ends, also when it fails: a container left
/// behind holds a port from 18100 on, which every other publish test uses (#6161). Only this server
/// instance's containers (its data folder) are touched. Made from a test server: before one exists, the
/// sweep would use the default instance, a real installation's (/var/lib/orch-publish).
struct Cleanup;

fn cleanup(_server: &T) -> Cleanup {
    Cleanup
}

impl Drop for Cleanup {
    fn drop(&mut self) {
        std::thread::spawn(|| {
            tokio::runtime::Builder::new_current_thread()
                .enable_all()
                .build()
                .unwrap()
                .block_on(orch_publish::runner::sweep_containers(&Default::default()))
        })
        .join()
        .ok();
    }
}

/// How many running containers the app has on the engine.
fn containers_of(app: &str) -> usize {
    let o = std::process::Command::new("docker")
        .env(
            "DOCKER_HOST",
            format!(
                "unix://{}",
                std::env::var("ORCH_PUBLISH_ENGINE_SOCKET")
                    .unwrap_or("/run/kiri/docker.sock".into())
            ),
        )
        .args([
            "ps",
            "-q",
            "--filter",
            &format!("label=orch.publish.app={app}"),
        ])
        .output()
        .unwrap();
    String::from_utf8_lossy(&o.stdout)
        .split_whitespace()
        .count()
}

#[tokio::test]
#[ignore = "needs a container engine"]
async fn container_of_a_failed_test_is_removed() {
    std::env::set_var("ORCH_PUBLISH_SANDBOX", "container");
    let failed = tokio::spawn(async {
        let t = setup_with(|c| c.health_secs = 60);
        let _clean = cleanup(&t);
        let ws = t.workspace("A", all_rights()).await;
        let toml = "name = \"cfail\"\nstack = \"python\"\nstart = \"python main.py\"\nhealth = \"/health\"\npublic = true\n";
        let r = t
            .api(
                &ws,
                "PUT",
                "/v1/apps/cfail",
                bundle(&[("app.toml", toml), ("main.py", PY)]),
            )
            .await;
        assert_eq!(r.status, 200, "{}", r.text());
        assert_eq!(containers_of("cfail"), 1);
        panic!("a test that fails with its app running");
    })
    .await;
    let why = failed.unwrap_err().into_panic();
    assert_eq!(
        why.downcast_ref::<&str>(),
        Some(&"a test that fails with its app running")
    );
    assert_eq!(containers_of("cfail"), 0, "container left behind");
}

#[tokio::test]
#[ignore = "needs a container engine"]
async fn container_python_and_docker_apps_deploy_redeploy_stop() {
    std::env::set_var("ORCH_PUBLISH_SANDBOX", "container");
    std::env::set_var("ORCH_PUBLISH_DOCKER_APPS", "1");
    let t = setup_with(|c| {
        c.health_secs = 60;
        c.build_secs = 600;
    });
    let _clean = cleanup(&t);
    let ws = t.workspace("A", basic_rights()).await;
    let py_toml =
        "name = \"cpy\"\nstack = \"python\"\nstart = \"python main.py\"\nhealth = \"/health\"\n";
    let dk_toml = "name = \"cdk\"\nstack = \"docker\"\nhealth = \"/health\"\n";
    for round in 0..2 {
        // second round = redeploy of both
        let r = t
            .api(
                &ws,
                "PUT",
                "/v1/apps/cpy",
                bundle(&[("app.toml", py_toml), ("main.py", PY)]),
            )
            .await;
        assert_eq!(r.status, 200, "round {round}: {}", r.text());
        let r = t
            .api(
                &ws,
                "PUT",
                "/v1/apps/cdk",
                bundle(&[
                    ("app.toml", dk_toml),
                    ("main.py", PY),
                    ("Dockerfile", DOCKERFILE),
                ]),
            )
            .await;
        assert_eq!(r.status, 200, "round {round}: {}", r.text());
    }
    for n in ["cpy", "cdk"] {
        let tok = t
            .api(
                &ws,
                "PUT",
                &format!("/v1/apps/{n}?new_token=1"),
                match n {
                    "cpy" => bundle(&[("app.toml", py_toml), ("main.py", PY)]),
                    _ => bundle(&[
                        ("app.toml", dk_toml),
                        ("main.py", PY),
                        ("Dockerfile", DOCKERFILE),
                    ]),
                },
            )
            .await
            .json()["view_token"]
            .as_str()
            .unwrap()
            .to_string();
        let g = call(
            &t.public,
            "GET",
            &format!("/a/{n}/?token={tok}"),
            &[],
            vec![],
        )
        .await;
        assert_eq!(g.status, 302);
        // a private app is served under its own secret path, where the token link leads
        let home = g.headers["location"].to_str().unwrap().to_string();
        let b = call(&t.public, "GET", &home, &[], vec![]).await;
        assert_eq!(b.status, 200, "{n}: {}", b.text());
        assert!(b.text().contains("0.0.0.0"), "{n}: {}", b.text());
        let s = t
            .api(&ws, "POST", &format!("/v1/apps/{n}/stop"), vec![])
            .await;
        assert_eq!(s.json()["status"], "stopped");
    }
    let left = std::process::Command::new("docker")
        .env(
            "DOCKER_HOST",
            format!(
                "unix://{}",
                std::env::var("ORCH_PUBLISH_ENGINE_SOCKET")
                    .unwrap_or("/run/kiri/docker.sock".into())
            ),
        )
        .args(["ps", "-a", "--filter", "label=orch.publish.app", "-q"])
        .output()
        .unwrap();
    assert!(
        String::from_utf8_lossy(&left.stdout).trim().is_empty(),
        "containers left"
    );
    std::env::remove_var("ORCH_PUBLISH_SANDBOX");
}

/// Scale to zero on the real engine: the idle container is stopped, the next request starts it again.
#[tokio::test]
#[ignore = "needs a container engine"]
async fn container_idle_app_sleeps_and_wakes_on_request() {
    std::env::set_var("ORCH_PUBLISH_SANDBOX", "container");
    let t = setup_with(|c| {
        c.health_secs = 60;
        c.idle_secs = 2;
        c.sleep_sweep_secs = 1;
    });
    let _clean = cleanup(&t);
    let ws = t.workspace("A", all_rights()).await;
    let toml = "name = \"nap\"\nstack = \"python\"\nstart = \"python main.py\"\nhealth = \"/health\"\npublic = true\n";
    let r = t
        .api(
            &ws,
            "PUT",
            "/v1/apps/nap",
            bundle(&[("app.toml", toml), ("main.py", PY)]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let running = || {
        let o = std::process::Command::new("docker")
            .env(
                "DOCKER_HOST",
                format!(
                    "unix://{}",
                    std::env::var("ORCH_PUBLISH_ENGINE_SOCKET")
                        .unwrap_or("/run/kiri/docker.sock".into())
                ),
            )
            .args(["ps", "--filter", "label=orch.publish.app=nap", "-q"])
            .output()
            .unwrap();
        !String::from_utf8_lossy(&o.stdout).trim().is_empty()
    };
    assert!(running());
    // the fast sweep (the same call the server's background task makes) puts it to sleep
    let t0 = std::time::Instant::now();
    while running() {
        assert!(t0.elapsed().as_secs() < 30, "container still running");
        orch_publish::apps::sleep_sweep(&t.st).await;
        tokio::time::sleep(std::time::Duration::from_millis(500)).await;
    }
    let l = t.api(&ws, "GET", "/v1/apps", vec![]).await.json();
    assert_eq!(l["items"][0]["status"], "running");
    assert_eq!(l["items"][0]["awake"], false);
    let w = std::time::Instant::now();
    let g = call(&t.public, "GET", "/a/nap/", &[], vec![]).await;
    println!("wake time: {} ms", w.elapsed().as_millis());
    assert_eq!(g.status, 200, "{}", g.text());
    assert!(g.text().contains("hello /a/nap"));
    assert!(running());
    t.api(&ws, "DELETE", "/v1/apps/nap", vec![]).await;
    std::env::remove_var("ORCH_PUBLISH_SANDBOX");
}

/// The race on the real engine: a container stop takes seconds (PID 1 ignores SIGTERM, so `docker stop` waits for
/// its timeout). A request that wakes the app while the sweeper is still stopping the old container must get its
/// answer, and the woken app must still run after the old stop has finished.
#[tokio::test]
#[ignore = "needs a container engine"]
async fn container_request_during_the_sleep_stop_keeps_the_woken_app() {
    std::env::set_var("ORCH_PUBLISH_SANDBOX", "container");
    let t = setup_with(|c| {
        c.health_secs = 60;
        c.idle_secs = 1;
        c.sleep_sweep_secs = 1;
    });
    let _clean = cleanup(&t);
    let ws = t.workspace("A", all_rights()).await;
    let toml = "name = \"race\"\nstack = \"python\"\nstart = \"python main.py\"\nhealth = \"/health\"\npublic = true\n";
    let r = t
        .api(
            &ws,
            "PUT",
            "/v1/apps/race",
            bundle(&[("app.toml", toml), ("main.py", PY)]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let running = || {
        let o = std::process::Command::new("docker")
            .env(
                "DOCKER_HOST",
                format!(
                    "unix://{}",
                    std::env::var("ORCH_PUBLISH_ENGINE_SOCKET")
                        .unwrap_or("/run/kiri/docker.sock".into())
                ),
            )
            .args(["ps", "--filter", "label=orch.publish.app=race", "-q"])
            .output()
            .unwrap();
        String::from_utf8_lossy(&o.stdout)
            .split_whitespace()
            .count()
    };
    tokio::time::sleep(std::time::Duration::from_millis(1500)).await; // idle long enough
    let (_, g) = tokio::join!(orch_publish::apps::sleep_sweep(&t.st), async {
        // arrive while the sweeper's `docker stop` of the old container is still waiting
        tokio::time::sleep(std::time::Duration::from_millis(300)).await;
        call(&t.public, "GET", "/a/race/", &[], vec![]).await
    });
    assert_eq!(g.status, 200, "request during the sleep stop: {}", g.text());
    // the old container's stop has finished by now (timeout 5 s); the woken one must still run and answer
    tokio::time::sleep(std::time::Duration::from_secs(7)).await;
    assert_eq!(running(), 1, "exactly the woken container runs");
    let g2 = call(&t.public, "GET", "/a/race/", &[], vec![]).await;
    assert_eq!(g2.status, 200, "after the old stop: {}", g2.text());
    let l = t.api(&ws, "GET", "/v1/apps", vec![]).await.json();
    assert_eq!(l["items"][0]["awake"], true);
    t.api(&ws, "DELETE", "/v1/apps/race", vec![]).await;
    std::env::remove_var("ORCH_PUBLISH_SANDBOX");
}

/// A build step that plants links where the server later cleans up must not make it touch the target.
#[tokio::test]
#[ignore = "needs a container engine"]
async fn container_build_cannot_aim_the_cleanup_at_another_folder() {
    std::env::set_var("ORCH_PUBLISH_SANDBOX", "container");
    let t = setup_with(|c| {
        c.health_secs = 60;
        c.build_secs = 600;
    });
    let _clean = cleanup(&t);
    let ws = t.workspace("A", basic_rights()).await;
    let victim = t.dir.path().join("victim");
    std::fs::create_dir_all(&victim).unwrap();
    std::fs::write(victim.join("keep.txt"), "x").unwrap();
    let setup_py = format!(
        "import os\nfrom setuptools import setup\nfor l in ('/app/.test-data', '/app/.step-x', '/app/data'):\n    try:\n        os.symlink({:?}, l)\n    except OSError:\n        pass\nsetup(name='pkg', version='1', py_modules=[])\n",
        victim.display().to_string()
    );
    let toml =
        "name = \"cpl\"\nstack = \"python\"\nstart = \"python main.py\"\nhealth = \"/health\"\n";
    let r = t
        .api(
            &ws,
            "PUT",
            "/v1/apps/cpl",
            bundle(&[
                ("app.toml", toml),
                ("main.py", PY),
                ("requirements.txt", "./pkg\n"),
                ("pkg/setup.py", &setup_py),
            ]),
        )
        .await;
    eprintln!("deploy: {} {}", r.status, r.text());
    assert!(victim.join("keep.txt").is_file(), "victim folder survived");
    let _ = t.api(&ws, "DELETE", "/v1/apps/cpl", vec![]).await;
    assert!(
        victim.join("keep.txt").is_file(),
        "victim survived the delete too"
    );
    std::env::remove_var("ORCH_PUBLISH_SANDBOX");
}

/// ORCH-5269: one app's limits reach the engine, and a backup of the running app holds it still and lets it go on.
#[tokio::test]
#[ignore]
async fn container_limits_awake_and_backup_of_one_app() {
    use serde_json::{json, Value};
    if std::env::var("ORCH_PUBLISH_TEST_ENGINE").is_err() {
        eprintln!("ORCH_PUBLISH_TEST_ENGINE not set; skipping");
        return;
    }
    std::env::set_var("ORCH_PUBLISH_SANDBOX", "container");
    let t = setup_with(|c| {
        c.health_secs = 60;
        c.idle_secs = 1;
        c.backup_min_free_mb = 0;
    });
    let _clean = cleanup(&t);
    let ws = t.workspace("A", all_rights()).await;
    // counts in a SQLite file, and says which memory limit it sees
    let src = r#"import os, sqlite3, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
D = os.environ["DATA_DIR"] + "/shop.db"
c = sqlite3.connect(D); c.execute("pragma journal_mode=wal")
c.execute("create table if not exists n(x integer)"); c.commit(); c.close()
def tick():
    c = sqlite3.connect(D)
    while True:
        c.execute("insert into n values(1)"); c.commit(); time.sleep(0.005)
threading.Thread(target=tick, daemon=True).start()
def limit():
    for p in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        if os.path.exists(p): return open(p).read().strip()
    return "?"
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        c = sqlite3.connect(D)
        ok = c.execute("pragma integrity_check").fetchone()[0]
        b = f"{ok} {c.execute('select count(*) from n').fetchone()[0]} {limit()}".encode()
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers()
        self.wfile.write(b)
    def log_message(self, *a): pass
ThreadingHTTPServer((os.environ["HOST"], int(os.environ["PORT"])), H).serve_forever()
"#;
    let toml = "name = \"cops\"\nstack = \"python\"\nstart = \"python main.py\"\nhealth = \"/\"\nstore = \"sqlite\"\npublic = true\n";
    let r = t
        .api(
            &ws,
            "PUT",
            "/v1/apps/cops",
            bundle(&[("app.toml", toml), ("main.py", src)]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let r = t
        .adm(
            "PATCH",
            "/admin/api/apps/cops/ops",
            json!({"memory_mb": 300, "cpus": 1, "awake": true, "backup": true}),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["restarted"], true);
    let see = || async {
        let r = call(&t.public, "GET", "/a/cops/", &[], vec![]).await;
        assert_eq!(r.status, 200, "{}", r.text());
        let s = r.text();
        let v: Vec<String> = s.split(' ').map(String::from).collect();
        assert_eq!(v[0], "ok", "{s}");
        (v[1].parse::<i64>().unwrap(), v[2].clone())
    };
    let (n, limit) = see().await;
    eprintln!("limit seen in the app: {limit}");
    if limit.parse::<u64>().is_ok() {
        assert_eq!(limit, (300u64 << 20).to_string());
    }
    let t0 = std::time::Instant::now();
    let r = t
        .adm("POST", "/admin/api/apps/cops/backups", Value::Null)
        .await;
    eprintln!("backup took {:?}", t0.elapsed());
    assert_eq!(r.status, 200, "{}", r.text());
    let id = r.json()["id"].as_str().unwrap().to_string();
    tokio::time::sleep(std::time::Duration::from_millis(1500)).await;
    let (more, _) = see().await;
    assert!(
        more > n + 20,
        "the app counts on after the backup: {n} {more}"
    );
    orch_publish::apps::sleep_sweep(&t.st).await;
    assert!(t.st.runner.is_alive("cops"), "awake");
    let r = t
        .adm(
            "POST",
            "/admin/api/apps/cops/restore",
            json!({"id": id, "start": true}),
        )
        .await;
    assert_eq!(r.json()["status"], "running", "{}", r.text());
    // its own database, whole, writable for the app's user again, and from before
    let (back, _) = see().await;
    assert!(back >= 1, "{back}");
    tokio::time::sleep(std::time::Duration::from_millis(500)).await;
    assert!(see().await.0 > back);
    t.adm("DELETE", "/admin/api/apps/cops", Value::Null).await;
}
