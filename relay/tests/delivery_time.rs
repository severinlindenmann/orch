//! ORCH-5031: how long the relay takes to hand a message to a waiting workspace while many others wait too
//! (R8.3: relay delivery under 2 s). A measurement, not a check: it prints the numbers and is run by name
//! (`cargo test --test delivery_time -- --ignored --nocapture`) to compare a change with develop.
mod common;
use common::*;
use serde_json::json;
use std::time::{Duration, Instant};

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
#[ignore = "a measurement, run by name"]
async fn delivery_to_a_waiting_workspace_with_many_others_waiting() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    t.rules(json!([rule(&a, &b, [true, false, false, false])]))
        .await;
    let wait = |w: &Ws, secs: u64| {
        let (http, base, id, token) = (
            t.http.clone(),
            t.base.clone(),
            w.id.clone(),
            w.token.clone(),
        );
        tokio::spawn(async move {
            let r = http
                .get(format!("{base}/v1/inbox?wait={secs}"))
                .header("x-orch-workspace", &id)
                .bearer_auth(&token)
                .send()
                .await
                .unwrap();
            let v: serde_json::Value = r.json().await.unwrap();
            (Instant::now(), v)
        })
    };
    // 200 other workspaces wait the whole time; every stored message wakes each of them
    let mut others = Vec::new();
    for i in 0..200 {
        let w = t.add_ws(&format!("W{i}")).await;
        others.push(wait(&w, 30));
    }
    tokio::time::sleep(Duration::from_millis(300)).await;
    let mut times = Vec::new();
    for i in 0..40 {
        let waiting = wait(&b, 10);
        tokio::time::sleep(Duration::from_millis(50)).await;
        let sent = Instant::now();
        let (s, v) = t
            .send(&a, &b.id, "text", json!({"text": format!("hi {i}")}))
            .await;
        assert_eq!(s, 201, "{v}");
        let (got, v) = waiting.await.unwrap();
        let ids: Vec<_> = v["items"]
            .as_array()
            .unwrap()
            .iter()
            .map(|m| m["id"].clone())
            .collect();
        assert_eq!(ids.len(), 1, "{v}");
        let (s, v) = t
            .call(&b, "POST", "/v1/inbox/ack", Some(json!({ "ids": ids })))
            .await;
        assert!(s < 300, "{v}");
        times.push(got.duration_since(sent));
    }
    for o in others {
        o.abort();
    }
    times.sort();
    eprintln!(
        "relay delivery with 200 waiting workspaces: median {:?}, slowest {:?} (40 messages)",
        times[times.len() / 2],
        times[times.len() - 1]
    );
}
