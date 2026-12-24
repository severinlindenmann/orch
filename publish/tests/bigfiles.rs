//! Big files in S3 (ORCH-4026), against an in-process fake S3 store that checks every body against the SHA-256 in its
//! header, does multipart uploads, ranges and listings, and can be switched off.
mod common;
use common::*;
use orch_publish::bigfiles;
use orch_publish::s3::S3Config;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashMap};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const OPEN_TOML: &str = "name = \"site\"\nstack = \"static\"\nabout = \"x\"\npublic = true\n";

#[derive(Default)]
struct Fake {
    objects: HashMap<String, (Vec<u8>, String)>,
    uploads: HashMap<String, BTreeMap<u32, Vec<u8>>>,
    down: bool,
    parts_seen: usize,
    /// uploads (PUT) answer 503, everything else works
    puts_fail: bool,
    /// wait this long after every MB of a PUT's body
    slow: Option<Duration>,
}

type FakeS3 = Arc<Mutex<Fake>>;

fn hexs(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

fn decode(p: &str) -> String {
    let b = p.as_bytes();
    let mut out = Vec::new();
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' && i + 2 < b.len() + 1 {
            out.push(u8::from_str_radix(&p[i + 1..i + 3], 16).unwrap());
            i += 3;
        } else {
            out.push(b[i]);
            i += 1;
        }
    }
    String::from_utf8(out).unwrap()
}

/// Reads a body with a pause after every MB; None when the client gave up.
async fn slow_body(body: axum::body::Body, wait: Duration) -> Option<Vec<u8>> {
    use http_body_util::BodyExt;
    let mut body = body;
    let mut out = Vec::new();
    let mut pauses = 0;
    while let Some(frame) = body.frame().await {
        if let Ok(d) = frame.ok()?.into_data() {
            out.extend_from_slice(&d);
        }
        while pauses < out.len() >> 20 {
            pauses += 1;
            tokio::time::sleep(wait).await;
        }
    }
    Some(out)
}

async fn fake_handler(
    axum::extract::State(f): axum::extract::State<FakeS3>,
    req: axum::extract::Request,
) -> axum::response::Response {
    use axum::http::StatusCode;
    use axum::response::IntoResponse;
    let (parts, body) = req.into_parts();
    let put = parts.method == axum::http::Method::PUT;
    let slow = f.lock().unwrap().slow.filter(|_| put);
    let body = match slow {
        Some(wait) => match slow_body(body, wait).await {
            Some(b) => b,
            None => return StatusCode::BAD_REQUEST.into_response(),
        },
        None => axum::body::to_bytes(body, 1 << 30).await.unwrap().to_vec(),
    };
    if put && !parts.headers.contains_key("content-length") {
        // a real store refuses an upload of unknown length
        return StatusCode::LENGTH_REQUIRED.into_response();
    }
    let mut g = f.lock().unwrap();
    if g.down || (put && g.puts_fail) {
        return StatusCode::SERVICE_UNAVAILABLE.into_response();
    }
    let auth = parts
        .headers
        .get("authorization")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    if !auth.starts_with("AWS4-HMAC-SHA256 Credential=testkey/") {
        return (
            StatusCode::FORBIDDEN,
            "<Error><Code>AccessDenied</Code></Error>",
        )
            .into_response();
    }
    let claimed = parts
        .headers
        .get("x-amz-content-sha256")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    if claimed != hexs(&Sha256::digest(&body)) {
        return (
            StatusCode::BAD_REQUEST,
            "<Error><Code>XAmzContentSHA256Mismatch</Code></Error>",
        )
            .into_response();
    }
    let q: HashMap<String, String> = parts
        .uri
        .query()
        .unwrap_or("")
        .split('&')
        .filter(|s| !s.is_empty())
        .map(|kv| {
            let (k, v) = kv.split_once('=').unwrap_or((kv, ""));
            (decode(k), decode(v))
        })
        .collect();
    let path = decode(parts.uri.path());
    let rest = path.strip_prefix("/bkt").unwrap();
    let method = parts.method.as_str();
    if rest.is_empty() || rest == "/" {
        // ListObjectsV2
        let prefix = q.get("prefix").cloned().unwrap_or_default();
        let mut xml = String::from("<ListBucketResult><IsTruncated>false</IsTruncated>");
        let mut keys: Vec<_> = g.objects.iter().collect();
        keys.sort_by_key(|(k, _)| (*k).clone());
        for (k, (d, lm)) in keys.into_iter().filter(|(k, _)| k.starts_with(&prefix)) {
            xml.push_str(&format!(
                "<Contents><Key>{}</Key><Size>{}</Size><LastModified>{lm}</LastModified></Contents>",
                k.replace('&', "&amp;"),
                d.len()
            ));
        }
        xml.push_str("</ListBucketResult>");
        return xml.into_response();
    }
    let key = rest.trim_start_matches('/').to_string();
    let now = chrono::Utc::now()
        .format("%Y-%m-%dT%H:%M:%S.000Z")
        .to_string();
    match method {
        "PUT" => {
            if let (Some(n), Some(id)) = (q.get("partNumber"), q.get("uploadId")) {
                g.parts_seen += 1;
                g.uploads
                    .get_mut(id)
                    .unwrap()
                    .insert(n.parse().unwrap(), body);
                return ([("etag", format!("\"p{n}\""))], "").into_response();
            }
            g.objects.insert(key, (body, now));
            StatusCode::OK.into_response()
        }
        "POST" if q.contains_key("uploads") => {
            let id = format!("up{}", g.uploads.len() + 1);
            g.uploads.insert(id.clone(), BTreeMap::new());
            format!("<InitiateMultipartUploadResult><UploadId>{id}</UploadId></InitiateMultipartUploadResult>")
                .into_response()
        }
        "POST" => {
            let id = q.get("uploadId").unwrap();
            let parts = g.uploads.remove(id).unwrap();
            let data: Vec<u8> = parts.into_values().flatten().collect();
            g.objects.insert(key, (data, now));
            "<CompleteMultipartUploadResult></CompleteMultipartUploadResult>".into_response()
        }
        "DELETE" => {
            if let Some(id) = q.get("uploadId") {
                g.uploads.remove(id);
            } else {
                g.objects.remove(&key);
            }
            StatusCode::NO_CONTENT.into_response()
        }
        "HEAD" | "GET" => {
            let Some((d, _)) = g.objects.get(&key) else {
                return StatusCode::NOT_FOUND.into_response();
            };
            if let Some(r) = parts
                .headers
                .get("range")
                .and_then(|v| v.to_str().ok())
                .and_then(|r| r.strip_prefix("bytes="))
            {
                let (a, b) = r.split_once('-').unwrap();
                let a: usize = a.parse().unwrap();
                let b: usize = b.parse::<usize>().unwrap().min(d.len() - 1);
                return (
                    StatusCode::PARTIAL_CONTENT,
                    [("content-range", format!("bytes {a}-{b}/{}", d.len()))],
                    d[a..=b].to_vec(),
                )
                    .into_response();
            }
            d.clone().into_response()
        }
        _ => StatusCode::METHOD_NOT_ALLOWED.into_response(),
    }
}

/// Starts the fake store; returns it and its address.
async fn fake_s3() -> (FakeS3, String) {
    let f: FakeS3 = Arc::default();
    let app = axum::Router::new()
        .fallback(fake_handler)
        .with_state(f.clone());
    // a small receive buffer: a slow read is felt by the sender at once, as on a slow line
    let sock = tokio::net::TcpSocket::new_v4().unwrap();
    sock.set_recv_buffer_size(128 * 1024).unwrap();
    sock.bind("127.0.0.1:0".parse().unwrap()).unwrap();
    let l = sock.listen(64).unwrap();
    let addr = format!("http://{}", l.local_addr().unwrap());
    tokio::spawn(async move { axum::serve(l, app).await.unwrap() });
    (f, addr)
}

fn s3cfg(endpoint: &str) -> S3Config {
    S3Config {
        endpoint: endpoint.into(),
        public_url: Some("https://files.test".into()),
        bucket: "bkt".into(),
        region: "garage".into(),
        key_id: "testkey".into(),
        secret: "test-only-not-a-secret".into(),
        threshold: 1024,
        prefix: String::new(),
        apps: HashMap::new(),
        ca_file: None,
    }
}

async fn with_s3() -> (T, FakeS3) {
    let (f, addr) = fake_s3().await;
    let t = setup_with(|c| c.s3 = Some(s3cfg(&addr)));
    (t, f)
}

/// An OPF1 body of `n` bytes (the server checks only the magic and the length).
fn blob(n: usize, fill: u8) -> Vec<u8> {
    let mut b = b"OPF1".to_vec();
    b.resize(n, fill);
    b
}

async fn upload(t: &T, ws: &(String, String), body: Vec<u8>) -> String {
    let r = t.api(ws, "POST", "/v1/files?days=7", body).await;
    assert_eq!(r.status, 201, "{}", r.text());
    r.json()["id"].as_str().unwrap().to_string()
}

async fn stored(t: &T, ws: &(String, String)) -> HashMap<String, Option<String>> {
    let r = t.api(ws, "GET", "/v1/files", vec![]).await;
    r.json()["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| {
            (
                i["id"].as_str().unwrap().to_string(),
                i["stored"].as_str().map(str::to_string),
            )
        })
        .collect()
}

#[tokio::test]
async fn settings_empty_keep_everything_on_the_disk() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let id = upload(&t, &ws, blob(50_000, 7)).await;
    assert_eq!(
        bigfiles::pass(&t.st).await,
        bigfiles::Pass::default(),
        "no store: the mover does nothing"
    );
    assert_eq!(stored(&t, &ws).await[&id], None, "no 'stored' field today");
    assert_eq!(
        t.adm("GET", "/admin/api/storage", serde_json::Value::Null)
            .await
            .json(),
        serde_json::json!({"s3": false})
    );
    assert!(t.dir.path().join("files").join(&id).is_file());
    let r = call(&t.public, "GET", &format!("/f/{id}/blob"), &[], vec![]).await;
    assert_eq!(r.status, 200);
    assert_eq!(r.body, blob(50_000, 7));
}

#[tokio::test]
async fn a_big_file_moves_to_s3_and_keeps_its_link() {
    let (t, f) = with_s3().await;
    let ws = t.workspace("A", all_rights()).await;
    let big = upload(&t, &ws, blob(5000, 1)).await;
    let small = upload(&t, &ws, blob(100, 2)).await;
    let s = stored(&t, &ws).await;
    assert_eq!(s[&big].as_deref(), Some("local"));
    let p = bigfiles::pass(&t.st).await;
    assert_eq!(p.moved, 1, "{p:?}");
    assert!(!t.dir.path().join("files").join(&big).exists());
    assert!(t.dir.path().join("files").join(&small).is_file());
    let s = stored(&t, &ws).await;
    assert_eq!(s[&big].as_deref(), Some("s3"));
    assert_eq!(s[&small].as_deref(), Some("local"));
    let key = {
        let g = f.lock().unwrap();
        assert_eq!(g.objects.len(), 1);
        g.objects.keys().next().unwrap().clone()
    };
    assert!(key.starts_with(&format!("{}/files/{big}/", ws.0)), "{key}");
    let r = call(&t.public, "GET", &format!("/f/{big}/blob"), &[], vec![]).await;
    assert_eq!(r.status, 200);
    assert_eq!(r.body, blob(5000, 1));
    assert!(r.headers.get("x-orch-expires-at").is_some());
    assert_eq!(r.headers["cache-control"], "no-store");
    // ORCH-4245: one byte range streams from S3 (206); open and suffix ranges are read against the stored size
    let url = format!("/f/{big}/blob");
    for (range, from, to) in [
        ("bytes=0-9", 0, 9),
        ("bytes=4990-", 4990, 4999),
        ("bytes=-3", 4997, 4999),
    ] {
        let r = call(&t.public, "GET", &url, &[("range", range)], vec![]).await;
        assert_eq!(r.status, 206, "{range}");
        assert_eq!(r.body, blob(5000, 1)[from..=to], "{range}");
        assert_eq!(
            r.headers["content-range"],
            format!("bytes {from}-{to}/5000").as_str()
        );
        assert_eq!(r.headers["cache-control"], "no-store");
        assert_eq!(r.headers["access-control-allow-origin"], "*");
    }
    let r = call(&t.public, "GET", &url, &[("range", "bytes=5000-")], vec![]).await;
    assert_eq!(r.status, 416);
    assert_eq!(r.headers["content-range"], "bytes */5000");
    // the page itself answers as before
    assert_eq!(
        call(&t.public, "GET", &format!("/f/{big}"), &[], vec![])
            .await
            .status,
        200
    );
    // a second pass has nothing to do
    assert_eq!(bigfiles::pass(&t.st).await.moved, 0);
}

#[tokio::test]
async fn replace_and_delete_drop_the_copy_in_s3() {
    let (t, f) = with_s3().await;
    let ws = t.workspace("A", all_rights()).await;
    let id = upload(&t, &ws, blob(5000, 1)).await;
    bigfiles::pass(&t.st).await;
    let first = f.lock().unwrap().objects.keys().next().unwrap().clone();
    // replace: the new content is served at once from the disk, the old object goes on the next pass
    let r = t
        .api(&ws, "PUT", &format!("/v1/files/{id}"), blob(6000, 9))
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let r = call(&t.public, "GET", &format!("/f/{id}/blob"), &[], vec![]).await;
    assert_eq!(r.body, blob(6000, 9));
    let p = bigfiles::pass(&t.st).await;
    assert_eq!((p.deleted, p.moved), (1, 1), "{p:?}");
    {
        let g = f.lock().unwrap();
        assert!(!g.objects.contains_key(&first));
        assert_eq!(g.objects.len(), 1);
    }
    let r = call(&t.public, "GET", &format!("/f/{id}/blob"), &[], vec![]).await;
    assert_eq!(r.body, blob(6000, 9));
    // delete
    let r = t
        .api(&ws, "DELETE", &format!("/v1/files/{id}"), vec![])
        .await;
    assert!(r.status.is_success(), "{}", r.text());
    assert_eq!(bigfiles::pass(&t.st).await.deleted, 1);
    assert!(f.lock().unwrap().objects.is_empty());
}

#[tokio::test]
async fn store_down_keeps_files_local_and_answers_temporarily_unavailable() {
    let (t, f) = with_s3().await;
    let ws = t.workspace("A", all_rights()).await;
    let moved = upload(&t, &ws, blob(5000, 1)).await;
    bigfiles::pass(&t.st).await;
    f.lock().unwrap().down = true;
    // a new big upload stays on the disk while the store is off
    let waiting = upload(&t, &ws, blob(5000, 3)).await;
    let p = bigfiles::pass(&t.st).await;
    assert_eq!(p.moved, 0);
    assert!(t.dir.path().join("files").join(&waiting).is_file());
    let r = call(&t.public, "GET", &format!("/f/{waiting}/blob"), &[], vec![]).await;
    assert_eq!(r.body, blob(5000, 3));
    // a moved file says "temporarily unavailable" (JSON for the file page), not an error page
    let r = call(&t.public, "GET", &format!("/f/{moved}/blob"), &[], vec![]).await;
    assert_eq!(r.status, 503);
    assert_eq!(r.headers["retry-after"], "60");
    assert_eq!(r.json()["error"]["code"], "temporarily_unavailable");
    // back on: after the short pause the file is served and the waiting one moves
    f.lock().unwrap().down = false;
    t.st.s3.as_ref().unwrap().reset_down();
    let r = call(&t.public, "GET", &format!("/f/{moved}/blob"), &[], vec![]).await;
    assert_eq!(r.status, 200);
    assert_eq!(bigfiles::pass(&t.st).await.moved, 1);
}

/// ORCH-5029: the limit is on time without progress, not on the whole part.
#[tokio::test]
async fn a_slow_part_uploads_and_only_a_stalled_one_fails() {
    use orch_publish::s3::{S3Error, Store, PART_BYTES};
    let (f, addr) = fake_s3().await;
    let limit = Duration::from_secs(2);
    let s = Store::with_stall(s3cfg(&addr), limit).unwrap();
    let d = tempfile::tempdir().unwrap();
    let path = d.path().join("big");
    let n = PART_BYTES as usize + 5000;
    std::fs::write(&path, blob(n, 4)).unwrap();
    // 16 MB at 4 MB a second: a full part takes twice the limit
    f.lock().unwrap().slow = Some(Duration::from_millis(250));
    let t0 = Instant::now();
    s.put_file("ws/slow", &path, "text/plain").await.unwrap();
    assert!(t0.elapsed() > limit + limit / 2, "{:?}", t0.elapsed());
    assert_eq!(f.lock().unwrap().parts_seen, 2);
    assert!(f.lock().unwrap().objects["ws/slow"].0 == blob(n, 4));
    // the store stops reading: the upload ends after the limit, and the store still counts as up
    f.lock().unwrap().slow = Some(Duration::from_secs(600));
    let t0 = Instant::now();
    let e = s.put_file("ws/stuck", &path, "text/plain").await;
    assert!(
        matches!(&e, Err(S3Error::Down(m)) if m.contains("no progress")),
        "{e:?}"
    );
    assert!(t0.elapsed() < limit * 5, "{:?}", t0.elapsed());
    assert!(!s.is_down());
}

#[tokio::test]
async fn a_failed_upload_keeps_moved_files_readable() {
    let (t, f) = with_s3().await;
    let ws = t.workspace("A", all_rights()).await;
    let moved = upload(&t, &ws, blob(5000, 1)).await;
    bigfiles::pass(&t.st).await;
    f.lock().unwrap().puts_fail = true;
    let waiting = upload(&t, &ws, blob(5000, 3)).await;
    let p = bigfiles::pass(&t.st).await;
    assert_eq!((p.moved, p.failed), (0, 1), "{p:?}");
    let url = format!("/f/{moved}/blob");
    let r = call(&t.public, "GET", &url, &[], vec![]).await;
    assert_eq!(r.status, 200);
    assert_eq!(r.body, blob(5000, 1));
    assert!(t.dir.path().join("files").join(&waiting).is_file());
    // the next pass tries again without waiting
    f.lock().unwrap().puts_fail = false;
    assert_eq!(bigfiles::pass(&t.st).await.moved, 1);
}

#[tokio::test]
async fn a_multipart_upload_for_a_file_above_the_part_size() {
    let (t, f) = with_s3().await;
    let ws = t.workspace("A", all_rights()).await;
    let n = orch_publish::s3::PART_BYTES as usize + 5000;
    let id = upload(&t, &ws, blob(n, 4)).await;
    assert_eq!(bigfiles::pass(&t.st).await.moved, 1);
    assert_eq!(f.lock().unwrap().parts_seen, 2);
    let r = call(&t.public, "GET", &format!("/f/{id}/blob"), &[], vec![]).await;
    assert_eq!(r.body.len(), n);
    assert!(r.body == blob(n, 4));
}

#[tokio::test]
async fn static_app_files_move_and_are_served_under_the_same_address() {
    let (t, f) = with_s3().await;
    let ws = t.workspace("A", all_rights()).await;
    let big = "z".repeat(4000);
    let r = t
        .api(
            &ws,
            "PUT",
            "/v1/apps/site",
            bundle(&[
                ("app.toml", OPEN_TOML),
                ("index.html", &"<p>page</p>".repeat(400)),
                ("data/big.bin", &big),
                ("pic.png", &big),
                ("small.txt", "hi"),
            ]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let p = bigfiles::pass(&t.st).await;
    assert_eq!(p.moved, 2, "big.bin and pic.png, never the page: {p:?}");
    // streamed, with ranges
    let r = call(&t.public, "GET", "/a/site/data/big.bin", &[], vec![]).await;
    assert_eq!(r.status, 200);
    assert_eq!(r.body, big.as_bytes());
    let r = call(
        &t.public,
        "GET",
        "/a/site/data/big.bin",
        &[("range", "bytes=0-9")],
        vec![],
    )
    .await;
    assert_eq!(r.status, 206);
    assert_eq!(r.body, b"zzzzzzzzzz");
    // ORCH-4245: a file of the app still on the disk answers a range too
    let r = call(
        &t.public,
        "GET",
        "/a/site/small.txt",
        &[("range", "bytes=-1")],
        vec![],
    )
    .await;
    assert_eq!(r.status, 206);
    assert_eq!(r.body, b"i");
    assert_eq!(r.headers["content-range"], "bytes 1-1/2");
    // a picture of an app open to everyone: a short presigned redirect on the public address
    let r = call(&t.public, "GET", "/a/site/pic.png", &[], vec![]).await;
    assert_eq!(r.status, 302);
    let loc = r.headers["location"].to_str().unwrap();
    assert!(loc.starts_with("https://files.test/bkt/"), "{loc}");
    assert!(loc.contains("X-Amz-Expires=60") && loc.contains("X-Amz-Credential=testkey"));
    assert_eq!(r.headers["cache-control"], "no-store");
    let r = call(
        &t.public,
        "GET",
        "/a/site/pic.png",
        &[("sec-fetch-mode", "no-cors")],
        vec![],
    )
    .await;
    assert_eq!(r.status, 302, "a plain <img> load still goes to the store");
    // ORCH-5481: what the page's script reads (fetch, a crossorigin picture, Web Audio) needs the allow
    // header, which the store does not send: it streams through publish, as before the file moved
    for h in [
        &[("origin", "null"), ("sec-fetch-mode", "cors")][..],
        &[("origin", "null")][..], // a browser without Sec-Fetch-Mode
    ] {
        let r = call(&t.public, "GET", "/a/site/pic.png", h, vec![]).await;
        assert_eq!(r.status, 200, "{h:?}");
        assert_eq!(r.body, big.as_bytes());
        assert_eq!(r.headers["access-control-allow-origin"], "null");
        assert_eq!(r.headers["content-type"], "image/png");
    }
    // the page and small files stay where they were
    assert!(call(&t.public, "GET", "/a/site/", &[], vec![])
        .await
        .text()
        .contains("page"));
    assert_eq!(
        call(&t.public, "GET", "/a/site/small.txt", &[], vec![])
            .await
            .body,
        b"hi"
    );
    // the app list says what is where
    let r = t.api(&ws, "GET", "/v1/apps", vec![]).await;
    let s = &r.json()["items"][0]["storage"];
    assert_eq!(s["s3_files"], 2, "{s}");
    assert_eq!(s["s3_bytes"], 8000);
    assert_eq!(s["local_files"], 3);
    // a new version: the old objects go, the new big files move
    let r = t
        .api(
            &ws,
            "PUT",
            "/v1/apps/site",
            bundle(&[("app.toml", OPEN_TOML), ("data/big.bin", &"y".repeat(3000))]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let p = bigfiles::pass(&t.st).await;
    assert_eq!((p.deleted, p.moved), (2, 1), "{p:?}");
    assert_eq!(f.lock().unwrap().objects.len(), 1);
    let r = call(&t.public, "GET", "/a/site/data/big.bin", &[], vec![]).await;
    assert_eq!(r.body, "y".repeat(3000).as_bytes());
    // the app goes: its objects too
    let r = t.api(&ws, "DELETE", "/v1/apps/site", vec![]).await;
    assert!(r.status.is_success(), "{}", r.text());
    assert_eq!(bigfiles::pass(&t.st).await.deleted, 1);
    assert!(f.lock().unwrap().objects.is_empty());
}

#[tokio::test]
async fn an_app_switched_off_keeps_its_files() {
    let (f, addr) = fake_s3().await;
    let t = setup_with(|c| {
        let mut s = s3cfg(&addr);
        s.apps.insert("site".into(), None);
        c.s3 = Some(s);
    });
    let ws = t.workspace("A", all_rights()).await;
    let r = t
        .api(
            &ws,
            "PUT",
            "/v1/apps/site",
            bundle(&[("app.toml", OPEN_TOML), ("big.bin", &"z".repeat(4000))]),
        )
        .await;
    assert_eq!(r.status, 200);
    assert_eq!(bigfiles::pass(&t.st).await.moved, 0);
    assert!(f.lock().unwrap().objects.is_empty());
}

#[tokio::test]
async fn leftover_check_counts_unknown_old_objects_only() {
    let (t, f) = with_s3().await;
    let ws = t.workspace("A", all_rights()).await;
    upload(&t, &ws, blob(5000, 1)).await;
    bigfiles::pass(&t.st).await;
    {
        let mut g = f.lock().unwrap();
        g.objects.insert(
            "old/stray".into(),
            (vec![0; 10], "2020-01-01T00:00:00.000Z".into()),
        );
        g.objects.insert(
            "new/stray".into(),
            (vec![0; 10], "2999-01-01T00:00:00.000Z".into()),
        );
    }
    let v = bigfiles::leftover_check(&t.st).await.unwrap();
    assert_eq!(v["count"], 1, "{v}");
    assert_eq!(v["bytes"], 10);
    assert_eq!(v["sample"][0], "old/stray");
    // reported only, never deleted
    assert_eq!(f.lock().unwrap().objects.len(), 3);
    // the admin sees it, never the secret
    let r = t
        .adm("GET", "/admin/api/storage", serde_json::Value::Null)
        .await;
    assert_eq!(r.status, 200);
    let j = r.json();
    assert_eq!(j["s3"], true);
    assert_eq!(j["objects"], 1);
    assert_eq!(j["leftovers"]["count"], 1);
    assert!(!r.text().contains("test-only-not-a-secret"));
}

#[tokio::test]
async fn files_in_s3_need_the_settings_to_start() {
    let (_f, addr) = fake_s3().await;
    let dir = tempfile::tempdir().unwrap();
    let mut cfg = orch_publish::Config::new(dir.path().to_path_buf(), ADMIN.into());
    cfg.update_note = dir.path().join("note.json");
    cfg.s3 = Some(s3cfg(&addr));
    {
        let st = orch_publish::new_state(cfg.clone()).unwrap();
        let admin = orch_publish::admin_router(st.clone());
        let r = call(
            &admin,
            "POST",
            "/admin/api/workspaces",
            &[
                ("x-orch-admin", ADMIN),
                ("content-type", "application/json"),
            ],
            serde_json::json!({"name": "A", "description": "d", "tags": [], "rights": all_rights()})
                .to_string()
                .into_bytes(),
        )
        .await;
        let j = r.json();
        let ws = (
            j["id"].as_str().unwrap().to_string(),
            j["token"].as_str().unwrap().to_string(),
        );
        let public = orch_publish::public_router(st.clone());
        let auth = format!("Bearer {}", ws.1);
        let r = call(
            &public,
            "POST",
            "/v1/files",
            &[("x-orch-workspace", &ws.0), ("authorization", &auth)],
            blob(5000, 1),
        )
        .await;
        assert_eq!(r.status, 201);
        assert_eq!(bigfiles::pass(&st).await.moved, 1);
    }
    // another bucket or prefix would leave the moved file without its object
    let mut other = cfg.clone();
    other.s3.as_mut().unwrap().prefix = "elsewhere".into();
    let e = orch_publish::new_state(other).err().unwrap().to_string();
    assert!(
        e.contains("under 'bkt/'") && e.contains("'bkt/elsewhere'"),
        "{e}"
    );
    // the same place starts
    assert!(orch_publish::new_state(cfg.clone()).is_ok());
    cfg.s3 = None;
    let e = orch_publish::new_state(cfg).err().unwrap().to_string();
    assert!(e.contains("1 files are stored in S3"), "{e}");
}

#[tokio::test]
async fn a_refused_delete_goes_to_the_back_and_leaves_after_ten_tries() {
    use orch_publish::db;
    let (t, _f) = with_s3().await;
    let c = t.st.db.lock().unwrap();
    db::s3_queue_delete(&c, "a", "2026-01-01T00:00:00Z").unwrap();
    db::s3_queue_delete(&c, "b", "2026-01-02T00:00:00Z").unwrap();
    assert!(!db::s3_delete_failed(&c, "a", "2026-01-03T00:00:00Z").unwrap());
    assert_eq!(db::s3_deletes(&c, 1).unwrap(), vec!["b".to_string()]);
    for _ in 0..8 {
        assert!(!db::s3_delete_failed(&c, "a", "2026-01-03T00:00:00Z").unwrap());
    }
    assert!(db::s3_delete_failed(&c, "a", "2026-01-03T00:00:00Z").unwrap());
    assert_eq!(db::s3_deletes(&c, 10).unwrap(), vec!["b".to_string()]);
}

/// Against a real S3-compatible store (Garage, MinIO): run by hand with ORCH_TEST_S3_ENDPOINT, _BUCKET, _KEY_ID
/// and _SECRET_FILE set (`cargo test --test bigfiles real_store -- --ignored`). Never against production data:
/// it writes and deletes objects below `orch-test/`.
#[tokio::test]
#[ignore]
async fn real_store_round_trip() {
    use orch_publish::s3::Store;
    let get = |k: &str| std::env::var(format!("ORCH_TEST_S3_{k}")).unwrap();
    let endpoint = get("ENDPOINT");
    let mut c = s3cfg(&endpoint);
    c.bucket = get("BUCKET");
    c.key_id = get("KEY_ID");
    c.secret = std::fs::read_to_string(get("SECRET_FILE"))
        .unwrap()
        .trim()
        .to_string();
    c.region = std::env::var("ORCH_TEST_S3_REGION").unwrap_or_else(|_| "garage".into());
    c.prefix = "orch-test".into();
    // presigned links on the same address (a real setup puts a public proxy in front)
    c.public_url = Some(endpoint.clone());
    let s = Store::new(c).unwrap();
    let d = tempfile::tempdir().unwrap();
    // one PUT, then a multipart upload; names with spaces and non-ASCII letters
    let small = d.path().join("small");
    std::fs::write(&small, b"hello real store").unwrap();
    let big = d.path().join("big");
    let n = orch_publish::s3::PART_BYTES as usize + 12345;
    let data: Vec<u8> = (0..n).map(|i| (i % 251) as u8).collect();
    std::fs::write(&big, &data).unwrap();
    let k1 = "ws/app/v1/a file ü.txt";
    let k2 = "ws/files/f_1/x";
    s.put_file(k1, &small, "text/plain").await.unwrap();
    let sha = s
        .put_file(k2, &big, "application/octet-stream")
        .await
        .unwrap();
    assert_eq!(sha, hexs(&Sha256::digest(&data)));
    assert_eq!(s.head(k1).await.unwrap(), Some(16));
    assert_eq!(s.head(k2).await.unwrap(), Some(n as u64));
    assert_eq!(s.head("ws/none").await.unwrap(), None);
    let r = s.get(k1, Some("bytes=0-4")).await.unwrap();
    assert_eq!(r.status().as_u16(), 206);
    assert_eq!(&r.bytes().await.unwrap()[..], b"hello");
    let r = s.get(k2, None).await.unwrap();
    assert!(r.bytes().await.unwrap()[..] == data[..]);
    let (items, _) = s.list(None).await.unwrap();
    let keys: Vec<_> = items.iter().map(|i| i.key.as_str()).collect();
    assert!(keys.contains(&k1) && keys.contains(&k2), "{keys:?}");
    // a presigned link works without any header
    let u = s.presign_get(k1, "text/plain", 60).unwrap();
    let r = reqwest::get(&u).await.unwrap();
    assert_eq!(r.status().as_u16(), 200, "{u}");
    assert_eq!(r.headers()["content-type"], "text/plain");
    assert_eq!(&r.bytes().await.unwrap()[..], b"hello real store");
    s.delete(k1).await.unwrap();
    s.delete(k2).await.unwrap();
    s.delete(k2).await.unwrap();
    assert_eq!(s.head(k1).await.unwrap(), None);
}

/// ORCH-5269: an app's backup is in S3 too, sealed; it comes back from there, and the store being down only waits.
#[tokio::test]
async fn app_backups_go_to_s3_and_come_back_from_there() {
    use orch_publish::{backup, db};
    use serde_json::{json, Value};
    let (f, addr) = fake_s3().await;
    let t = setup_with(|c| {
        c.s3 = Some(s3cfg(&addr));
        c.backup_min_free_mb = 0;
    });
    let ws = t.workspace("A", all_rights()).await;
    let toml = "name = \"shop\"\nstack = \"static\"\npublic = true\n";
    let r = t
        .api(
            &ws,
            "PUT",
            "/v1/apps/shop?days=7",
            bundle(&[("app.toml", toml), ("index.html", "hi")]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let data = t.dir.path().join("apps/shop/data");
    std::fs::create_dir_all(&data).unwrap();
    std::fs::write(data.join("order"), "a very private order").unwrap();
    let on = json!({"backup": true});
    let r = t.adm("PATCH", "/admin/api/apps/shop/ops", on).await;
    assert_eq!(r.status, 200, "{}", r.text());

    f.lock().unwrap().puts_fail = true;
    backup::tick(&t.st).await;
    let list = || db::backups(&t.st.db.lock().unwrap(), Some("shop")).unwrap();
    let ops = || backup::ops_json(&t.st, "shop", &ws.0)["backup"].clone();
    assert!(list()[0].local && !list()[0].s3);
    assert!(ops()["error"].as_str().unwrap().contains("S3"), "{}", ops());
    f.lock().unwrap().puts_fail = false;
    t.st.s3.as_ref().unwrap().reset_down();
    backup::tick(&t.st).await;
    assert_eq!(list().len(), 1, "sent again, not made again");
    assert!(list()[0].s3);
    assert_eq!(ops()["error"], Value::Null);
    assert_eq!(ops()["off_server"], true);
    let key = backup::s3_key("shop", &list()[0].id);
    {
        let g = f.lock().unwrap();
        let sealed = &g.objects[&key].0;
        assert!(!sealed.windows(12).any(|w| w == b"very private"));
    }
    // known to the leftover check
    f.lock().unwrap().objects.get_mut(&key).unwrap().1 = "2020-01-01T00:00:00.000Z".into();
    assert_eq!(bigfiles::leftover_check(&t.st).await.unwrap()["count"], 0);

    std::fs::remove_dir_all(t.dir.path().join("backups/shop")).unwrap();
    std::fs::write(data.join("order"), "broken").unwrap();
    let id = json!({"id": list()[0].id});
    let r = t.adm("POST", "/admin/api/apps/shop/restore", id).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(
        std::fs::read_to_string(data.join("order")).unwrap(),
        "a very private order"
    );
}

/// ORCH-5069: a plain download link of `body` behind a path of this server, and its id.
async fn plain(t: &T, ws: &(String, String), body: &[u8]) -> (String, String) {
    let (auth, len) = (format!("Bearer {}", ws.1), body.len().to_string());
    let h = [
        ("x-orch-workspace", ws.0.as_str()),
        ("authorization", auth.as_str()),
        ("content-length", len.as_str()),
    ];
    let uri = "/v1/files/raw?name=book.pdf&hours=2";
    let r = call(&t.public, "POST", uri, &h, body.to_vec()).await;
    assert_eq!(r.status, 201, "{}", r.text());
    let id = r.json()["id"].as_str().unwrap().to_string();
    (format!("/d/{id}/book.pdf"), id)
}

fn varied(n: usize) -> Vec<u8> {
    (0..n).map(|i| (i * 31 % 251) as u8).collect()
}

#[tokio::test]
async fn a_plain_link_works_from_s3_and_its_end_removes_the_copy_there() {
    let (t, f) = with_s3().await;
    let rights = serde_json::json!({"raw": true});
    let ws = t.workspace("A", rights).await;
    let body = varied(300_000);
    for stop in [true, false] {
        let (path, id) = plain(&t, &ws, &body).await;
        assert_eq!(bigfiles::pass(&t.st).await.moved, 1);
        assert!(!t.dir.path().join("files").join(&id).exists());
        let key = f.lock().unwrap().objects.keys().next().unwrap().clone();
        assert!(!key.contains(&id), "the id is the link's secret: {key}");
        let r = call(&t.public, "GET", &path, &[], vec![]).await;
        assert_eq!(r.status, 200, "through publish, never a redirect");
        assert!(r.body == body);
        assert_eq!(r.headers["cache-control"], "no-store");
        assert!(r.headers["content-disposition"]
            .to_str()
            .unwrap()
            .starts_with("attachment;"));
        let h = [("range", "bytes=299990-")];
        let r = call(&t.public, "GET", &path, &h, vec![]).await;
        assert_eq!(r.status, 206);
        assert_eq!(r.body, body[299_990..]);
        f.lock().unwrap().down = true;
        let r = call(&t.public, "GET", &path, &[], vec![]).await;
        assert_eq!(r.status, 503);
        assert!(!r.headers.contains_key("content-disposition"));
        f.lock().unwrap().down = false;
        t.st.s3.as_ref().unwrap().reset_down();
        if stop {
            let r = t
                .api(&ws, "DELETE", &format!("/v1/files/{id}"), vec![])
                .await;
            assert_eq!(r.status, 204);
        } else {
            {
                let c = t.st.db.lock().unwrap();
                orch_publish::db::update_file_expiry(&c, &id, "2026-01-01T00:00:00Z").unwrap();
            }
            let r = call(&t.public, "GET", &path, &[], vec![]).await;
            assert_eq!(r.status, 410, "ended before the clean-up");
            orch_publish::sweep::sweep(&t.st).await;
        }
        let r = call(&t.public, "GET", &path, &[], vec![]).await;
        assert_eq!(r.status, 404);
        bigfiles::pass(&t.st).await;
        assert!(f.lock().unwrap().objects.is_empty());
    }
}

#[tokio::test]
async fn a_plain_download_that_runs_while_the_file_moves_stays_whole() {
    use http_body_util::BodyExt;
    use tower::ServiceExt;
    let (t, _f) = with_s3().await;
    let ws = t.workspace("A", serde_json::json!({"raw": true})).await;
    let body = varied(3_000_000);
    let (path, id) = plain(&t, &ws, &body).await;
    let req = axum::http::Request::get(&path)
        .body(axum::body::Body::empty())
        .unwrap();
    let r = t.public.clone().oneshot(req).await.unwrap();
    let mut b = r.into_body();
    let mut got = b
        .frame()
        .await
        .unwrap()
        .unwrap()
        .into_data()
        .unwrap()
        .to_vec();
    assert!(got.len() < body.len());
    assert_eq!(bigfiles::pass(&t.st).await.moved, 1);
    assert!(!t.dir.path().join("files").join(&id).exists());
    while let Some(x) = b.frame().await {
        got.extend_from_slice(&x.unwrap().into_data().unwrap());
    }
    assert!(got == body);
    // and requests at any moment of a move all get the whole file
    let (path, _) = plain(&t, &ws, &body).await;
    let mover = tokio::spawn({
        let st = t.st.clone();
        async move { bigfiles::pass(&st).await }
    });
    let mut n = 0;
    while !mover.is_finished() || n < 3 {
        let r = call(&t.public, "GET", &path, &[], vec![]).await;
        assert_eq!(r.status, 200);
        assert!(r.body == body);
        n += 1;
    }
    assert_eq!(mover.await.unwrap().moved, 1);
}
