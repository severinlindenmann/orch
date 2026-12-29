//! ORCH-5032: a stop (every update restarts the relay) finishes what is under way and then ends.
mod common;
use common::*;
use serde_json::json;
use std::time::{Duration, Instant};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::oneshot;
use tokio::task::JoinHandle;

struct Running {
    public: String,
    admin: std::net::SocketAddr,
    stop: oneshot::Sender<()>,
    done: JoinHandle<Result<(), String>>,
}

/// The relay's own `serve`, on new ports beside the test server, with the same data.
async fn run(t: &T) -> Running {
    let pl = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let al = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let public = format!("http://{}", pl.local_addr().unwrap());
    let admin = al.local_addr().unwrap();
    let (stop, stopped) = oneshot::channel();
    let app = t.app.clone();
    let done = tokio::spawn(orch_relay::serve(pl, al, app, async {
        let _ = stopped.await;
    }));
    Running {
        public,
        admin,
        stop,
        done,
    }
}

/// An admin request whose body is only half there.
async fn half_a_request(admin: std::net::SocketAddr) -> (TcpStream, String) {
    let body = json!({"name": "Slow one", "description": "d", "tags": ["x"]}).to_string();
    let (first, rest) = body.split_at(10);
    let mut s = TcpStream::connect(admin).await.unwrap();
    let head = format!(
        "POST /admin/api/workspaces HTTP/1.1\r\nHost: {admin}\r\nX-Orch-Admin: {ADMIN}\r\n\
         Content-Type: application/json\r\nContent-Length: {}\r\n\r\n{first}",
        body.len()
    );
    s.write_all(head.as_bytes()).await.unwrap();
    tokio::time::sleep(Duration::from_millis(200)).await;
    (s, rest.to_string())
}

#[tokio::test]
async fn a_request_under_way_is_answered_and_new_ones_are_not_taken() {
    let t = start().await;
    let r = run(&t).await;
    let (mut s, rest) = half_a_request(r.admin).await;
    r.stop.send(()).unwrap();
    tokio::time::sleep(Duration::from_millis(200)).await;
    assert!(
        TcpStream::connect(r.admin).await.is_err(),
        "still listening"
    );
    assert!(!r.done.is_finished(), "did not wait for the request");
    s.write_all(rest.as_bytes()).await.unwrap();
    let mut answer = vec![0; 64];
    let n = s.read(&mut answer).await.unwrap();
    let answer = String::from_utf8_lossy(&answer[..n]).to_string();
    assert!(answer.starts_with("HTTP/1.1 201"), "{answer}");
    drop(s);
    r.done.await.unwrap().unwrap();
}

#[tokio::test]
async fn an_open_stream_and_a_long_wait_end_at_once() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let (code, v) = t.phone_code(&[&a.id], json!({"kind": "phone"})).await;
    assert_eq!(code, 201, "{v}");
    let pairing = v["link"].as_str().unwrap().split("code=").nth(1).unwrap();
    let paired: serde_json::Value = t
        .http
        .post(format!("{}/v1/phone/pair", t.base))
        .json(&json!({"code": pairing, "name": "dev"}))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let r = run(&t).await;
    let mut stream = t
        .http
        .get(format!("{}/v1/feed/live", r.public))
        .header("X-Orch-Phone", paired["phone_id"].as_str().unwrap())
        .header(
            "Authorization",
            format!("Bearer {}", paired["token"].as_str().unwrap()),
        )
        .send()
        .await
        .unwrap();
    assert_eq!(stream.status(), 200);
    let wait = t
        .http
        .get(format!("{}/v1/inbox?wait=30", r.public))
        .header("X-Orch-Workspace", &a.id)
        .header("Authorization", format!("Bearer {}", a.token))
        .send();
    let wait = tokio::spawn(wait);
    tokio::time::sleep(Duration::from_millis(300)).await;
    let asked = Instant::now();
    r.stop.send(()).unwrap();
    let got = wait.await.unwrap().unwrap();
    assert_eq!(got.status(), 200);
    while stream.chunk().await.unwrap().is_some() {}
    drop(stream);
    r.done.await.unwrap().unwrap();
    assert!(
        asked.elapsed() < Duration::from_secs(5),
        "{:?}",
        asked.elapsed()
    );
}

#[tokio::test]
async fn a_push_on_its_way_is_waited_for() {
    let t = start().await;
    let r = run(&t).await;
    let push = t.app.push_out();
    r.stop.send(()).unwrap();
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert!(!r.done.is_finished());
    drop(push);
    tokio::time::timeout(Duration::from_secs(2), r.done)
        .await
        .unwrap()
        .unwrap()
        .unwrap();
}

#[tokio::test]
async fn a_request_that_never_ends_is_cut_after_the_drain_time() {
    let t = start().await;
    let r = run(&t).await;
    let (_held, _) = half_a_request(r.admin).await;
    let asked = Instant::now();
    r.stop.send(()).unwrap();
    r.done.await.unwrap().unwrap();
    let took = asked.elapsed();
    assert!(
        took >= orch_relay::DRAIN && took < orch_relay::DRAIN + Duration::from_secs(3),
        "{took:?}"
    );
}

/// The program itself: SIGTERM, as systemd sends it, ends it with success.
#[test]
fn sigterm_ends_the_program_cleanly() {
    let d = tempfile::tempdir().unwrap();
    std::fs::write(d.path().join("master.key"), [7u8; 32]).unwrap();
    let free = || {
        std::net::TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap()
            .to_string()
    };
    let (public, admin) = (free(), free());
    let mut child = std::process::Command::new(env!("CARGO_BIN_EXE_orch-relay"))
        .arg("--allow-root")
        .env_clear()
        .env("ORCH_RELAY_LISTEN", &public)
        .env("ORCH_RELAY_ADMIN_LISTEN", &admin)
        .env("ORCH_RELAY_DATA_DIR", d.path().join("data"))
        .env("ORCH_RELAY_ADMIN_TOKEN", ADMIN)
        .env("ORCH_RELAY_MASTER_KEY_FILE", d.path().join("master.key"))
        .stdout(std::process::Stdio::null())
        .spawn()
        .unwrap();
    let until = Instant::now() + Duration::from_secs(20);
    while std::net::TcpStream::connect(&public).is_err() {
        assert!(Instant::now() < until, "did not start");
        std::thread::sleep(Duration::from_millis(50));
    }
    // the port is bound a moment before the servers run
    std::thread::sleep(Duration::from_millis(500));
    // SAFETY: the pid of the child this test started and still owns
    assert_eq!(unsafe { libc::kill(child.id() as i32, libc::SIGTERM) }, 0);
    let status = loop {
        if let Some(s) = child.try_wait().unwrap() {
            break s;
        }
        if Instant::now() > until {
            child.kill().unwrap();
            panic!("did not stop");
        }
        std::thread::sleep(Duration::from_millis(50));
    };
    assert!(status.success(), "{status:?}");
}
