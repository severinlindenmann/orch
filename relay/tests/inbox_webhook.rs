//! Inbox webhook addresses: `POST /v1/webhooks {inbox: true}` and `/inbox/<id>` take ONE FILE per call.
mod common;
use common::*;
use serde_json::{json, Value};
use std::sync::atomic::Ordering::Relaxed;

const DAY: i64 = 86_400;

/// The Inbox upload slots are one set for the whole process, so the tests of this file take turns.
async fn serial() -> tokio::sync::MutexGuard<'static, ()> {
    static M: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());
    M.lock().await
}

async fn make_inbox(t: &T, w: &Ws, mode: &str) -> (String, String) {
    let (s, v) = t
        .call(
            w,
            "POST",
            "/v1/webhooks",
            Some(json!({"mode": mode, "ticket": "t_7k3f9q", "inbox": true})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(v["inbox"], true);
    let url = v["url"].as_str().unwrap();
    assert!(url.starts_with("https://relay.test/inbox/wh_"), "{url}");
    let path = url.strip_prefix("https://relay.test").unwrap();
    (
        v["id"].as_str().unwrap().to_string(),
        format!("{}{}", t.base, path),
    )
}

async fn make_plain(t: &T, w: &Ws) -> (String, String) {
    let (s, v) = t
        .call(
            w,
            "POST",
            "/v1/webhooks",
            Some(json!({"mode": "permanent"})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let path = v["url"]
        .as_str()
        .unwrap()
        .strip_prefix("https://relay.test")
        .unwrap();
    (
        v["id"].as_str().unwrap().to_string(),
        format!("{}{}", t.base, path),
    )
}

async fn put(t: &T, url: &str, body: Vec<u8>) -> reqwest::Response {
    t.http.post(url).body(body).send().await.unwrap()
}

fn count(t: &T, sql: &str) -> i64 {
    t.app
        .db
        .lock()
        .unwrap()
        .query_row(sql, [], |r| r.get(0))
        .unwrap()
}

fn nothing_stored(t: &T) {
    assert_eq!(
        count(t, "SELECT COUNT(*) FROM messages WHERE type='webhook'"),
        0
    );
    assert_eq!(count(t, "SELECT COUNT(*) FROM blobs"), 0);
    assert_eq!(count(t, "SELECT COUNT(*) FROM webhook_blobs"), 0);
    let files = std::fs::read_dir(t.app.blob_path("x").parent().unwrap())
        .unwrap()
        .count();
    assert_eq!(files, 0, "no blob file left");
}

async fn fetch(t: &T, w: &Ws, blob: &str) -> reqwest::Response {
    t.http
        .get(format!("{}/v1/blobs/{blob}", t.base))
        .header("X-Orch-Workspace", &w.id)
        .header("Authorization", format!("Bearer {}", w.token))
        .send()
        .await
        .unwrap()
}

#[tokio::test]
async fn a_file_lands_in_the_inbox_and_only_that_workspace_can_fetch_it() {
    let _g = serial().await;
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let (id, url) = make_inbox(&t, &a, "permanent").await;
    let data: Vec<u8> = vec![0xff, 0xfe, 0x00, 0x80, b'a', 0xc3, 0x28, 0x01];
    let r = t
        .http
        .put(format!("{url}&name=report.pdf&text=Hello%0Aworld&other=1"))
        .header("content-type", "application/pdf")
        .body(data.clone())
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 202);
    let v: Value = r.json().await.unwrap();
    assert_eq!(v["ok"], true);
    assert_eq!(v["size"], data.len());
    let items = t.inbox(&a).await;
    assert_eq!(items.len(), 1);
    let m = &items[0];
    assert_eq!(m["type"], "webhook");
    assert_eq!(m["from"], format!("webhook:{id}"));
    assert_eq!(m["ticket"], "t_7k3f9q");
    assert_eq!(m["body"]["inbox"], true);
    assert_eq!(m["body"]["verified"], false);
    assert_eq!(m["body"]["webhook_id"], id);
    assert_eq!(m["body"]["text"], "Hello\nworld");
    let f = &m["body"]["file"];
    assert_eq!(f["name"], "report.pdf");
    assert_eq!(f["size"], data.len());
    assert_eq!(f["content_type"], "application/pdf");
    assert_eq!(f["sha256"], v["sha256"]);
    let blob = f["blob_id"].as_str().unwrap();
    let r = fetch(&t, &a, blob).await;
    assert_eq!(r.status(), 200);
    assert_eq!(r.bytes().await.unwrap().to_vec(), data);
    // nobody else
    assert_eq!(fetch(&t, &b, blob).await.status(), 404);
    // the list says it is an Inbox address
    let (_, l) = t.call(&a, "GET", "/v1/webhooks", None).await;
    assert_eq!(l["items"][0]["inbox"], true);
    let (_, p) = {
        let (pid, _) = make_plain(&t, &a).await;
        let (_, l) = t.call(&a, "GET", "/v1/webhooks", None).await;
        let it = l["items"]
            .as_array()
            .unwrap()
            .iter()
            .find(|i| i["id"] == pid)
            .unwrap()
            .clone();
        (0, it)
    };
    assert_eq!(p["inbox"], false);
}

#[tokio::test]
async fn text_is_optional_and_a_phone_style_reader_gets_no_blob() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    assert_eq!(put(&t, &url, b"x".to_vec()).await.status(), 202);
    let items = t.inbox(&a).await;
    assert!(items[0]["body"].get("text").is_none());
    assert_eq!(items[0]["body"]["file"]["name"], "file");
    assert_eq!(items[0]["body"]["file"]["content_type"], "");
}

#[tokio::test]
async fn old_path_and_plain_webhooks_do_not_mix() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (id, url) = make_inbox(&t, &a, "permanent").await;
    let old = url.replace("/inbox/", "/webhook/");
    let r = put(&t, &old, b"x".to_vec()).await;
    assert_eq!(r.status(), 404);
    let unknown = t
        .http
        .post(format!("{}/webhook/wh_nope?token=whk_x", t.base))
        .body("x")
        .send()
        .await
        .unwrap();
    assert_eq!(unknown.status(), 404);
    assert_eq!(
        r.json::<Value>().await.unwrap(),
        unknown.json::<Value>().await.unwrap()
    );
    let (_, plain) = make_plain(&t, &a).await;
    let r = put(&t, &plain.replace("/webhook/", "/inbox/"), b"x".to_vec()).await;
    assert_eq!(r.status(), 404);
    assert_eq!(
        count(
            &t,
            &format!("SELECT COUNT(*) FROM messages WHERE from_addr='webhook:{id}'")
        ),
        0
    );
}

#[tokio::test]
async fn wrong_token_is_401_and_stores_nothing() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    let bad = url.split("token=").next().unwrap().to_string() + "token=whk_wrong";
    assert_eq!(put(&t, &bad, b"x".to_vec()).await.status(), 401);
    nothing_stored(&t);
}

#[tokio::test]
async fn a_file_over_25_mb_is_413_and_a_body_without_length_is_411() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, url) = make_inbox(&t, &a, "once").await;
    let big = vec![b'a'; 25 * 1024 * 1024 + 1];
    assert_eq!(put(&t, &url, big.clone()).await.status(), 413);
    // no Content-Length: 411 before anything is taken
    let chunks: Vec<Result<Vec<u8>, std::io::Error>> =
        big.chunks(1024 * 1024).map(|c| Ok(c.to_vec())).collect();
    let r = t
        .http
        .post(&url)
        .body(reqwest::Body::wrap_stream(futures_util::stream::iter(
            chunks,
        )))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 411);
    let v: Value = r.json().await.unwrap();
    assert_eq!(
        v["message"],
        "Send the file with its length (Content-Length)."
    );
    nothing_stored(&t);
    // a refused call did not use up the once webhook
    assert_eq!(put(&t, &url, b"ok".to_vec()).await.status(), 202);
}

#[tokio::test]
async fn an_empty_body_is_422() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    let r = t
        .http
        .post(&url)
        .header("content-length", "0")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 422);
    assert_eq!(
        r.json::<Value>().await.unwrap()["message"],
        "Send the file as the body."
    );
    nothing_stored(&t);
}

#[tokio::test]
async fn the_daily_call_cap_is_429_with_retry_after_and_stores_nothing_more() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    t.app.webhook_inbox_calls_per_day.store(2, Relaxed);
    let (id, url) = make_inbox(&t, &a, "permanent").await;
    assert_eq!(put(&t, &url, b"1".to_vec()).await.status(), 202);
    assert_eq!(put(&t, &url, b"2".to_vec()).await.status(), 202);
    let r = put(&t, &url, b"3".to_vec()).await;
    assert_eq!(r.status(), 429);
    let retry: i64 = r.headers()["retry-after"]
        .to_str()
        .unwrap()
        .parse()
        .unwrap();
    assert!((1..=DAY).contains(&retry), "{retry}");
    assert_eq!(r.json::<Value>().await.unwrap()["error"], "rate_limited");
    let n = count(
        &t,
        &format!("SELECT COUNT(*) FROM messages WHERE from_addr='webhook:{id}'"),
    );
    assert_eq!(n, 2);
    assert_eq!(count(&t, "SELECT COUNT(*) FROM blobs"), 2);
    // another Inbox address has its own count
    let (_, url2) = make_inbox(&t, &a, "permanent").await;
    assert_eq!(put(&t, &url2, b"1".to_vec()).await.status(), 202);
}

#[tokio::test]
async fn the_daily_byte_cap_is_429_and_a_refused_call_uses_no_bytes() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    t.app.webhook_inbox_bytes_per_day.store(100, Relaxed);
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    let r = put(&t, &url, vec![b'a'; 101]).await;
    assert_eq!(r.status(), 429);
    assert!(r.headers().contains_key("retry-after"));
    nothing_stored(&t);
    assert_eq!(put(&t, &url, vec![b'a'; 60]).await.status(), 202);
    assert_eq!(put(&t, &url, vec![b'a'; 41]).await.status(), 429);
    assert_eq!(put(&t, &url, vec![b'a'; 40]).await.status(), 202);
    assert_eq!(count(&t, "SELECT COUNT(*) FROM blobs"), 2);
}

#[tokio::test]
async fn concurrent_calls_cannot_both_pass_the_cap() {
    let _g = serial().await;
    let t = start().await;
    t.app.webhook_inbox_calls_per_day.store(3, Relaxed);
    let now = orch_relay::util::now();
    let mut hs = vec![];
    for _ in 0..16 {
        let app = t.app.clone();
        hs.push(std::thread::spawn(move || {
            app.webhook_admit_inbox("wh_x", 1, now).is_ok()
        }));
    }
    let ok = hs
        .into_iter()
        .filter(|_| true)
        .map(|h| h.join().unwrap())
        .filter(|x| *x)
        .count();
    assert_eq!(ok, 3);
}

#[tokio::test]
async fn a_once_inbox_webhook_takes_one_file_then_410() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, url) = make_inbox(&t, &a, "once").await;
    assert_eq!(put(&t, &url, b"one".to_vec()).await.status(), 202);
    assert_eq!(put(&t, &url, b"two".to_vec()).await.status(), 410);
    assert_eq!(t.inbox(&a).await.len(), 1);
    assert_eq!(count(&t, "SELECT COUNT(*) FROM blobs"), 1);
}

#[tokio::test]
async fn file_names_are_cleaned() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    let long = "x".repeat(300);
    let cases = [
        ("..%2F..%2Fetc%2Fpasswd", "etcpasswd"),
        ("..%5C..%5Cwin.ini", "win.ini"),
        ("a%0Ab%0D.txt", "ab.txt"),
        ("%E2%80%AEgpj.exe", "gpj.exe"),
        ("%20%20.hidden%20", "hidden"),
        ("..", "file"),
        ("", "file"),
        (long.as_str(), &long[..200]),
    ];
    for (raw, want) in cases {
        assert_eq!(
            put(&t, &format!("{url}&name={raw}"), b"x".to_vec())
                .await
                .status(),
            202
        );
        let items = t.inbox(&a).await;
        let last = items.last().unwrap();
        assert_eq!(last["body"]["file"]["name"], want, "{raw}");
    }
}

#[tokio::test]
async fn text_is_cut_and_cleaned() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    let words = "w".repeat(2500);
    put(
        &t,
        &format!("{url}&text=a%00b%1Bc%0Ad{words}"),
        b"x".to_vec(),
    )
    .await;
    let items = t.inbox(&a).await;
    let text = items[0]["body"]["text"].as_str().unwrap();
    assert!(text.starts_with("abc\nd"));
    assert_eq!(text.chars().count(), 2000);
}

#[tokio::test]
async fn inbox_with_verify_or_a_non_bool_is_refused_at_create() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (s, v) = t
        .call(
            &a,
            "POST",
            "/v1/webhooks",
            Some(json!({"mode": "permanent", "inbox": true, "verify": "github"})),
        )
        .await;
    assert_eq!(s, 422);
    assert_eq!(v["message"], "An Inbox address takes no verify.");
    for bad in [json!("yes"), json!(1)] {
        let (s, _) = t
            .call(
                &a,
                "POST",
                "/v1/webhooks",
                Some(json!({"mode": "permanent", "inbox": bad})),
            )
            .await;
        assert_eq!(s, 422);
    }
    let (_, l) = t.call(&a, "GET", "/v1/webhooks", None).await;
    assert!(l["items"].as_array().unwrap().is_empty());
}

#[tokio::test]
async fn purge_keeps_the_blob_while_the_message_is_there_and_removes_both_after() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    assert_eq!(put(&t, &url, b"keep me".to_vec()).await.status(), 202);
    let blob = t.inbox(&a).await[0]["body"]["file"]["blob_id"]
        .as_str()
        .unwrap()
        .to_string();
    {
        let c = t.app.db.lock().unwrap();
        orch_relay::store::purge(
            &c,
            &t.app.key,
            t.dir.path(),
            orch_relay::util::now() + 89 * DAY,
        )
        .unwrap();
    }
    assert_eq!(count(&t, "SELECT COUNT(*) FROM webhook_blobs"), 1);
    assert_eq!(fetch(&t, &a, &blob).await.status(), 200);
    {
        let c = t.app.db.lock().unwrap();
        orch_relay::store::purge(
            &c,
            &t.app.key,
            t.dir.path(),
            orch_relay::util::now() + 91 * DAY,
        )
        .unwrap();
    }
    assert_eq!(count(&t, "SELECT COUNT(*) FROM webhook_blobs"), 0);
    assert_eq!(count(&t, "SELECT COUNT(*) FROM blobs"), 0);
    assert!(!t.app.blob_path(&blob).exists());
}

/// A request whose body stays open: one chunk is sent, the rest never arrives until `tx` is dropped.
fn open_body() -> (
    tokio::sync::mpsc::Sender<Result<Vec<u8>, std::io::Error>>,
    reqwest::Body,
) {
    let (tx, rx) = tokio::sync::mpsc::channel(4);
    let s =
        futures_util::stream::unfold(rx, |mut rx| async move { rx.recv().await.map(|c| (c, rx)) });
    (tx, reqwest::Body::wrap_stream(s))
}

fn spawn_open(
    t: &T,
    url: &str,
) -> (
    tokio::sync::mpsc::Sender<Result<Vec<u8>, std::io::Error>>,
    tokio::task::JoinHandle<u16>,
) {
    let (tx, body) = open_body();
    let (c, u) = (t.http.clone(), url.to_string());
    let h = tokio::spawn(async move {
        c.post(u)
            .header("content-length", "8")
            .body(body)
            .send()
            .await
            .unwrap()
            .status()
            .as_u16()
    });
    (tx, h)
}

async fn settle() {
    tokio::time::sleep(std::time::Duration::from_millis(300)).await;
}

#[tokio::test]
async fn inbox_uploads_have_their_own_bucket() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, u1) = make_inbox(&t, &a, "permanent").await;
    let (_, u2) = make_inbox(&t, &a, "permanent").await;
    let (_, u3) = make_inbox(&t, &a, "permanent").await;
    let (tx1, h1) = spawn_open(&t, &u1);
    tx1.send(Ok(b"part".to_vec())).await.unwrap();
    settle().await;
    // a second parallel call to the same address
    let r = put(&t, &u1, b"x".to_vec()).await;
    assert_eq!(r.status(), 429);
    // the workspace's own uploads still work (also two at once)
    let own = t
        .http
        .post(format!("{}/v1/blobs", t.base))
        .header("X-Orch-Workspace", &a.id)
        .header("Authorization", format!("Bearer {}", a.token))
        .body(b"mine".to_vec())
        .send()
        .await
        .unwrap();
    assert_eq!(own.status(), 201);
    // another address of the same workspace takes the second place, a third is refused
    let (tx2, h2) = spawn_open(&t, &u2);
    tx2.send(Ok(b"part".to_vec())).await.unwrap();
    settle().await;
    assert_eq!(put(&t, &u3, b"x".to_vec()).await.status(), 429);
    let own = t
        .http
        .post(format!("{}/v1/blobs", t.base))
        .header("X-Orch-Workspace", &a.id)
        .header("Authorization", format!("Bearer {}", a.token))
        .body(b"mine too".to_vec())
        .send()
        .await
        .unwrap();
    assert_eq!(own.status(), 201);
    tx1.send(Ok(b"more".to_vec())).await.unwrap();
    tx2.send(Ok(b"more".to_vec())).await.unwrap();
    drop(tx1);
    drop(tx2);
    assert_eq!(h1.await.unwrap(), 202);
    assert_eq!(h2.await.unwrap(), 202);
    // places are given back
    assert_eq!(put(&t, &u1, b"x".to_vec()).await.status(), 202);
    assert!(t.app.inbox_uploads.lock().unwrap().is_empty());
}

#[tokio::test]
async fn a_used_up_day_is_refused_before_the_body_is_read() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    t.app.webhook_inbox_calls_per_day.store(1, Relaxed);
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    assert_eq!(put(&t, &url, b"1".to_vec()).await.status(), 202);
    // the body never arrives; the answer comes anyway
    let (_tx, body) = open_body();
    let r = tokio::time::timeout(
        std::time::Duration::from_secs(5),
        t.http
            .post(&url)
            .header("content-length", "1")
            .body(body)
            .send(),
    )
    .await
    .expect("answered without the body")
    .unwrap();
    assert_eq!(r.status(), 429);
    assert!(r.headers().contains_key("retry-after"));
    // the same for the bytes, by the announced size
    t.app.webhook_inbox_calls_per_day.store(100, Relaxed);
    t.app.webhook_inbox_bytes_per_day.store(100, Relaxed);
    let (_tx2, body2) = open_body();
    let r = tokio::time::timeout(
        std::time::Duration::from_secs(5),
        t.http
            .post(&url)
            .header("content-length", "101")
            .body(body2)
            .send(),
    )
    .await
    .expect("answered without the body")
    .unwrap();
    assert_eq!(r.status(), 429);
    assert_eq!(count(&t, "SELECT COUNT(*) FROM blobs"), 1);
}

#[tokio::test]
async fn inbox_calls_cannot_hold_the_slots_of_workspace_uploads() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    t.app.upload_wait_ms.store(300, Relaxed);
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    // every Inbox slot taken: Inbox calls wait, then 503; workspace uploads are not touched
    let held = orch_relay::api::INBOX_UPLOADS
        .acquire_many(orch_relay::api::INBOX_UPLOADS_AT_ONCE as u32)
        .await
        .unwrap();
    let r = put(&t, &url, b"x".to_vec()).await;
    assert_eq!(r.status(), 503);
    nothing_stored(&t);
    let own = t
        .http
        .post(format!("{}/v1/blobs", t.base))
        .header("X-Orch-Workspace", &a.id)
        .header("Authorization", format!("Bearer {}", a.token))
        .body(b"mine".to_vec())
        .send()
        .await
        .unwrap();
    assert_eq!(own.status(), 201);
    drop(held);
    assert_eq!(put(&t, &url, b"x".to_vec()).await.status(), 202);
}

#[tokio::test]
async fn a_full_inbox_answers_507_until_files_are_fetched_and_gone() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let b = t.add_ws("B").await;
    t.app.inbox_store_max.store(100, Relaxed);
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    let (_, url_b) = make_inbox(&t, &b, "permanent").await;
    assert_eq!(put(&t, &url, vec![b'a'; 60]).await.status(), 202);
    let r = put(&t, &url, vec![b'a'; 41]).await;
    assert_eq!(r.status(), 507);
    assert_eq!(
        r.json::<Value>().await.unwrap()["message"],
        "This workspace's Inbox is full on the relay. Try again once it has fetched its files."
    );
    assert_eq!(count(&t, "SELECT COUNT(*) FROM blobs"), 1);
    // the room is per workspace
    assert_eq!(put(&t, &url_b, vec![b'a'; 90]).await.status(), 202);
    // a message that is gone gives its room back
    t.app
        .db
        .lock()
        .unwrap()
        .execute("DELETE FROM messages WHERE to_addr=?1", [&a.id])
        .unwrap();
    assert_eq!(put(&t, &url, vec![b'a'; 41]).await.status(), 202);
}

async fn ack_all(t: &T, w: &Ws) {
    let ids: Vec<Value> = t.inbox(w).await.iter().map(|m| m["id"].clone()).collect();
    let (s, _) = t
        .call(w, "POST", "/v1/inbox/ack", Some(json!({ "ids": ids })))
        .await;
    assert_eq!(s, 204);
}

fn purge_at(t: &T, at: i64) {
    let c = t.app.db.lock().unwrap();
    orch_relay::store::purge(&c, &t.app.key, t.dir.path(), at).unwrap();
}

#[tokio::test]
async fn a_full_inbox_has_room_again_once_the_file_is_acked_and_fetched() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    t.app.inbox_store_max.store(100, Relaxed);
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    assert_eq!(put(&t, &url, vec![b'a'; 60]).await.status(), 202);
    let blob = t.inbox(&a).await[0]["body"]["file"]["blob_id"]
        .as_str()
        .unwrap()
        .to_string();
    assert_eq!(put(&t, &url, vec![b'b'; 60]).await.status(), 507);
    // the workspace acks a message when it is saved, before it fetches the file: that file still counts
    ack_all(&t, &a).await;
    assert_eq!(put(&t, &url, vec![b'b'; 60]).await.status(), 507);
    assert_eq!(fetch(&t, &a, &blob).await.status(), 200);
    assert_eq!(put(&t, &url, vec![b'b'; 60]).await.status(), 202);
    // the second file is not fetched yet: it counts
    assert_eq!(put(&t, &url, vec![b'c'; 60]).await.status(), 507);
}

#[tokio::test]
async fn a_file_fetched_but_not_acked_still_counts() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    t.app.inbox_store_max.store(100, Relaxed);
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    assert_eq!(put(&t, &url, vec![b'a'; 60]).await.status(), 202);
    let blob = t.inbox(&a).await[0]["body"]["file"]["blob_id"]
        .as_str()
        .unwrap()
        .to_string();
    assert_eq!(fetch(&t, &a, &blob).await.status(), 200);
    assert_eq!(put(&t, &url, vec![b'b'; 60]).await.status(), 507);
    ack_all(&t, &a).await;
    assert_eq!(put(&t, &url, vec![b'b'; 60]).await.status(), 202);
}

#[tokio::test]
async fn a_fetched_file_leaves_the_disk_after_a_day_and_one_not_fetched_stays() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    assert_eq!(put(&t, &url, b"fetched".to_vec()).await.status(), 202);
    assert_eq!(put(&t, &url, b"waits".to_vec()).await.status(), 202);
    let blobs: Vec<String> = t
        .inbox(&a)
        .await
        .iter()
        .map(|m| m["body"]["file"]["blob_id"].as_str().unwrap().to_string())
        .collect();
    ack_all(&t, &a).await;
    assert_eq!(fetch(&t, &a, &blobs[0]).await.status(), 200);
    let now = orch_relay::util::now();
    purge_at(&t, now + DAY / 2);
    // a download that broke off can be repeated for a day
    assert_eq!(fetch(&t, &a, &blobs[0]).await.status(), 200);
    purge_at(&t, now + DAY + 60);
    assert!(!t.app.blob_path(&blobs[0]).exists());
    assert_eq!(fetch(&t, &a, &blobs[0]).await.status(), 404);
    assert!(t.app.blob_path(&blobs[1]).exists());
    assert_eq!(fetch(&t, &a, &blobs[1]).await.status(), 200);
    assert_eq!(
        count(&t, "SELECT COUNT(*) FROM messages WHERE type='webhook'"),
        2
    );
}

#[tokio::test]
async fn files_on_the_disk_never_pass_the_limit_the_oldest_fetched_one_goes_first() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let b = t.add_ws("B").await;
    t.app.inbox_store_max.store(100, Relaxed);
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    let (_, url_b) = make_inbox(&t, &b, "permanent").await;
    let mut blobs = Vec::new();
    for (w, u, n) in [(&b, &url_b, 90), (&a, &url, 40), (&a, &url, 40)] {
        assert_eq!(put(&t, u, vec![b'a'; n]).await.status(), 202);
        let blob = t.inbox(w).await[0]["body"]["file"]["blob_id"]
            .as_str()
            .unwrap()
            .to_string();
        ack_all(&t, w).await;
        assert_eq!(fetch(&t, w, &blob).await.status(), 200);
        blobs.push(blob);
    }
    // 80 of 100 are fetched and still there: 30 more takes only the oldest of this workspace away
    assert_eq!(put(&t, &url, vec![b'c'; 30]).await.status(), 202);
    let there: Vec<bool> = blobs.iter().map(|b| t.app.blob_path(b).exists()).collect();
    assert_eq!(there, [true, false, true]);
    assert_eq!(fetch(&t, &a, &blobs[1]).await.status(), 404);
}

#[tokio::test]
async fn files_acked_before_the_relay_kept_fetches_count_as_fetched_after_the_update() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    t.app.inbox_store_max.store(100, Relaxed);
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    assert_eq!(put(&t, &url, vec![b'a'; 30]).await.status(), 202);
    ack_all(&t, &a).await;
    assert_eq!(put(&t, &url, vec![b'b'; 30]).await.status(), 202);
    {
        let c = t.app.db.lock().unwrap();
        c.execute_batch("ALTER TABLE webhook_blobs DROP COLUMN fetched_at")
            .unwrap();
        orch_relay::webhooks::init(&c).unwrap();
        orch_relay::webhooks::init(&c).unwrap(); // the next start changes nothing
    }
    assert_eq!(
        count(
            &t,
            "SELECT COUNT(*) FROM webhook_blobs WHERE fetched_at IS NOT NULL"
        ),
        1
    );
    assert_eq!(put(&t, &url, vec![b'c'; 70]).await.status(), 202);
}

#[tokio::test]
async fn a_workspace_can_have_20_inbox_addresses() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    for _ in 0..20 {
        make_inbox(&t, &a, "permanent").await;
    }
    let (s, v) = t
        .call(
            &a,
            "POST",
            "/v1/webhooks",
            Some(json!({"mode": "permanent", "inbox": true})),
        )
        .await;
    assert_eq!(s, 422);
    assert_eq!(
        v["message"],
        "A workspace can have at most 20 Inbox addresses. Delete one first: orch relay webhook delete <id>."
    );
    // plain webhooks and other workspaces are not counted
    make_plain(&t, &a).await;
    let b = t.add_ws("B").await;
    make_inbox(&t, &b, "permanent").await;
}

#[tokio::test]
async fn text_drops_hidden_characters() {
    let _g = serial().await;
    let t = start().await;
    let a = t.add_ws("A").await;
    let (_, url) = make_inbox(&t, &a, "permanent").await;
    // bidi override, zero-width space, line separator, soft hyphen, a tag character; newline stays
    let raw = "a%E2%80%AEb%E2%80%8Bc%E2%80%A8d%C2%ADe%F3%A0%80%81f%0Ag";
    assert_eq!(
        put(&t, &format!("{url}&text={raw}"), b"x".to_vec())
            .await
            .status(),
        202
    );
    let items = t.inbox(&a).await;
    assert_eq!(items[0]["body"]["text"], "abcdef\ng");
}
