//! ORCH-4843: what one workspace may send, store and download.
mod common;
use common::*;
use serde_json::json;
use std::sync::atomic::Ordering::Relaxed;

async fn upload(t: &T, w: &Ws, bytes: Vec<u8>) -> reqwest::Response {
    t.http
        .post(format!("{}/v1/blobs", t.base))
        .header("X-Orch-Workspace", &w.id)
        .bearer_auth(&w.token)
        .body(bytes)
        .send()
        .await
        .unwrap()
}

async fn download(t: &T, w: &Ws, id: &str) -> reqwest::Response {
    t.http
        .get(format!("{}/v1/blobs/{id}", t.base))
        .header("X-Orch-Workspace", &w.id)
        .bearer_auth(&w.token)
        .send()
        .await
        .unwrap()
}

async fn blob_id(r: reqwest::Response) -> String {
    assert_eq!(r.status(), 201);
    let v: serde_json::Value = r.json().await.unwrap();
    v["blob_id"].as_str().unwrap().to_string()
}

async fn note(t: &T, from: &Ws, to: &Ws) -> u16 {
    t.send(from, &to.id, "update", json!({"title": "t", "text": "x"}))
        .await
        .0
}

#[tokio::test]
async fn messages_and_uploads_have_a_limit_a_minute_for_each_workspace() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    t.rules(json!([{"from": a.id, "to": b.id, "kinds": ["update"]},
        {"from": b.id, "to": a.id, "kinds": ["update"]}]))
        .await;
    t.app.sends_per_minute.store(1, Relaxed);
    // three calls: at most one new minute can begin between them, so one of them is over the limit
    let got = [
        note(&t, &a, &b).await,
        upload(&t, &a, vec![1]).await.status().as_u16(),
        note(&t, &a, &b).await,
    ];
    assert!(got.contains(&429), "{got:?}");
    assert_ne!(
        note(&t, &b, &a).await,
        429,
        "another workspace has its own count"
    );
}

#[tokio::test]
async fn full_file_space_refuses_files_only_and_full_message_space_refuses_messages_only() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    t.rules(json!([{"from": a.id, "to": b.id, "kinds": ["update"]}]))
        .await;
    t.app.files_store_max.store(10, Relaxed);
    assert_eq!(upload(&t, &a, vec![0; 8]).await.status(), 201);
    let r = upload(&t, &a, vec![0; 8]).await;
    assert_eq!(r.status(), 507);
    let v: serde_json::Value = r.json().await.unwrap();
    assert_eq!(v["error"], "insufficient_storage", "{v}");
    assert_eq!(note(&t, &a, &b).await, 201);
    assert_eq!(upload(&t, &b, vec![0; 8]).await.status(), 201);

    // a refused message takes no space (no rule from B to A), a stored one does
    t.app.messages_store_max.store(1, Relaxed);
    assert_eq!(note(&t, &b, &a).await, 403);
    assert_eq!(note(&t, &b, &a).await, 403);
    assert_eq!(note(&t, &b, &a).await, 403);
    t.app.message_bytes.lock().unwrap().clear();
    assert_eq!(note(&t, &a, &b).await, 507);
    assert_eq!(upload(&t, &a, vec![0; 2]).await.status(), 201);
}

#[tokio::test]
async fn a_workspaces_downloads_are_limited_until_the_files_are_taken() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    // far more than the socket buffers hold, so an unread answer keeps its slot
    let big = vec![7u8; 24 * 1024 * 1024];
    let id = blob_id(upload(&t, &a, big.clone()).await).await;
    let other = blob_id(upload(&t, &b, vec![1, 2, 3]).await).await;
    t.app.upload_wait_ms.store(200, Relaxed);
    let mut open = vec![];
    for _ in 0..orch_relay::wslimits::DOWNLOADS_AT_ONCE {
        let r = download(&t, &a, &id).await;
        assert_eq!(r.status(), 200);
        assert_eq!(r.content_length(), Some(big.len() as u64));
        open.push(r);
    }
    assert_eq!(download(&t, &a, &id).await.status(), 429);
    assert_eq!(download(&t, &b, &other).await.status(), 200);
    // one answer read to its end frees its slot, and so does one that is given up
    assert_eq!(open.pop().unwrap().bytes().await.unwrap(), big);
    t.app.upload_wait_ms.store(5_000, Relaxed);
    assert_eq!(download(&t, &a, &id).await.status(), 200);
    drop(open);
}
