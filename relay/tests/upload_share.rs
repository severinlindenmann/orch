//! ORCH-4009: one workspace cannot hold every upload slot by trickling bytes. Each workspace gets at most
//! `ORCH_RELAY_UPLOADS_PER_WORKSPACE` (2) uploads in flight (more: 429 before the body), and an upload that stays below the
//! minimum average speed after the grace time is dropped (408), giving its slot back.
//! One test function: the upload slots are process-wide, so tests in this binary must not run side by side.
mod common;
use common::*;
use serde_json::Value;
use std::sync::atomic::Ordering::Relaxed;

fn trickle(
    t: &T,
    w: &Ws,
    len: usize,
) -> (
    tokio::sync::mpsc::Sender<Vec<u8>>,
    tokio::task::JoinHandle<(u16, Value)>,
) {
    let (tx, rx) = tokio::sync::mpsc::channel::<Vec<u8>>(4);
    let body = reqwest::Body::wrap_stream(futures_util::stream::unfold(rx, |mut rx| async move {
        rx.recv().await.map(|c| (Ok::<_, std::io::Error>(c), rx))
    }));
    let req = t
        .http
        .post(format!("{}/v1/blobs", t.base))
        .header("X-Orch-Workspace", &w.id)
        .header("Authorization", format!("Bearer {}", w.token))
        .header("Content-Length", len.to_string())
        .body(body);
    let h = tokio::spawn(async move {
        match req.send().await {
            Ok(r) => (r.status().as_u16(), r.json().await.unwrap_or(Value::Null)),
            Err(_) => (0, Value::Null),
        }
    });
    (tx, h)
}

async fn upload(t: &T, w: &Ws, data: Vec<u8>) -> (u16, Value) {
    let r = t
        .http
        .post(format!("{}/v1/blobs", t.base))
        .header("X-Orch-Workspace", &w.id)
        .header("Authorization", format!("Bearer {}", w.token))
        .body(data)
        .send()
        .await
        .unwrap();
    (r.status().as_u16(), r.json().await.unwrap_or(Value::Null))
}

async fn wait_for(t: &T, ws: &str, n: usize) {
    for _ in 0..200 {
        if t.app
            .ws_uploads
            .lock()
            .unwrap()
            .get(ws)
            .copied()
            .unwrap_or(0)
            == n
        {
            return;
        }
        tokio::time::sleep(std::time::Duration::from_millis(10)).await;
    }
    panic!("{ws} never had {n} uploads in flight");
}

#[tokio::test]
async fn a_trickling_workspace_cannot_block_another_workspace_upload() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    // shorter waits for the test: 1 s for a slot, the grace time 0.6 s (in production 5 s and 30 s)
    t.app.upload_wait_ms.store(1_000, Relaxed);
    t.app.upload_grace_ms.store(600, Relaxed);
    assert_eq!(t.app.ws_uploads_per_workspace.load(Relaxed), 2);
    assert_eq!(t.app.ws_upload_min_bps.load(Relaxed), 32 * 1024);

    // A opens its two uploads and sends a byte now and then (the attack: 100 MB announced, 1 byte at a time)
    let (tx1, h1) = trickle(&t, &a, 100 * 1024 * 1024);
    let (tx2, h2) = trickle(&t, &a, 100 * 1024 * 1024);
    tx1.send(vec![1]).await.unwrap();
    tx2.send(vec![1]).await.unwrap();
    wait_for(&t, &a.id, 2).await;

    // a third from A is refused at once, before its body: its share is used up
    let (s, v) = upload(&t, &a, vec![3u8; 10]).await;
    assert_eq!((s, v["error"].as_str()), (429, Some("rate_limited")), "{v}");

    // B still gets a slot and uploads while A trickles
    let (s, v) = upload(&t, &b, vec![4u8; 10]).await;
    assert_eq!(s, 201, "{v}");

    // past the grace time A is far below 32 KB/s on average: both are dropped on the clock (408), without
    // waiting for another byte or for the 20 s idle limit
    let started = std::time::Instant::now();
    for h in [h1, h2] {
        let (s, v) = tokio::time::timeout(std::time::Duration::from_secs(5), h)
            .await
            .expect("a trickling upload kept its slot")
            .unwrap();
        // the relay answers 408; a client still sending may see the closed connection instead (0)
        assert!(matches!(s, 408 | 0), "{s} {v}");
        if s == 408 {
            assert_eq!(v["error"].as_str(), Some("request_timeout"), "{v}");
        }
    }
    assert!(started.elapsed() < std::time::Duration::from_secs(5));
    drop((tx1, tx2));
    wait_for(&t, &a.id, 0).await;
    assert!(t.app.ws_uploads.lock().unwrap().is_empty(), "no entry left");

    // a normal upload after the grace time is fast enough and passes; A can upload again
    let (s, v) = upload(&t, &a, vec![5u8; 64 * 1024]).await;
    assert_eq!(s, 201, "{v}");
    assert!(t.app.ws_uploads.lock().unwrap().is_empty());
}
