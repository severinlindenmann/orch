//! Plain download links (ORCH-5069): one unencrypted file behind an address that ends in its name.
mod common;
use axum::body::{Body, Bytes};
use axum::http::Request;
use common::*;
use serde_json::{json, Value};
use tower::ServiceExt;

const MB: usize = 1024 * 1024;

fn raw_rights() -> Value {
    json!({"files": true, "apps": false, "permanent": true, "public": false, "raw": true})
}

/// The bytes of a PDF of `n` bytes: every part differs, so a piece in the wrong place shows.
fn pdf(n: usize) -> Vec<u8> {
    let mut b = b"%PDF-1.7\n".to_vec();
    b.extend((0..n as u32).flat_map(|i| i.wrapping_mul(2654435761).to_le_bytes()));
    b.truncate(n);
    b
}

async fn post(t: &T, ws: &(String, String), query: &str, body: Vec<u8>) -> Resp {
    let (auth, len) = (format!("Bearer {}", ws.1), body.len().to_string());
    call(
        &t.public,
        "POST",
        &format!("/v1/files/raw?{query}"),
        &[
            ("x-orch-workspace", &ws.0),
            ("authorization", &auth),
            ("content-length", &len),
        ],
        body,
    )
    .await
}

/// The path of a link this server gave out.
fn path(r: &Resp) -> String {
    let u = r.json()["url"].as_str().unwrap().to_string();
    u.strip_prefix("https://publish.test").unwrap().to_string()
}

async fn get(t: &T, path: &str) -> Resp {
    call(&t.public, "GET", path, &[], vec![]).await
}

fn on_disk(t: &T) -> Vec<String> {
    std::fs::read_dir(t.dir.path().join("files"))
        .unwrap()
        .map(|e| e.unwrap().file_name().into_string().unwrap())
        .collect()
}

fn set_end(t: &T, id: &str, at: &str) {
    let c = t.st.db.lock().unwrap();
    orch_publish::db::update_file_expiry(&c, id, at).unwrap();
}

#[tokio::test]
async fn a_plain_file_downloads_unchanged_and_is_never_a_page() {
    let t = setup();
    let ws = t.workspace("A", raw_rights()).await;
    let body = pdf(3 * MB + 17);
    let r = post(
        &t,
        &ws,
        "name=Fotobuch%20Z%C3%BCrich.pdf&hours=24",
        body.clone(),
    )
    .await;
    assert_eq!(r.status, 201, "{}", r.text());
    let p = path(&r);
    let id = r.json()["id"].as_str().unwrap().to_string();
    assert_eq!(p, format!("/d/{id}/Fotobuch%20Z%C3%BCrich.pdf"));
    assert_eq!(
        id.len(),
        28,
        "26 random characters: the id is the whole secret"
    );
    assert_eq!(on_disk(&t), [id.as_str()], "no part file is left");

    let r = get(&t, &p).await;
    assert_eq!(r.status, 200);
    assert!(r.body == body, "the bytes are the same");
    for (h, v) in [
        ("content-type", "application/octet-stream"),
        (
            "content-disposition",
            "attachment; filename=\"Fotobuch Z_rich.pdf\"; filename*=UTF-8''Fotobuch%20Z%C3%BCrich.pdf",
        ),
        ("x-content-type-options", "nosniff"),
        ("content-security-policy", "default-src 'none'; sandbox"),
        ("referrer-policy", "no-referrer"),
        ("cache-control", "no-store"),
        ("accept-ranges", "bytes"),
    ] {
        assert_eq!(r.headers[h], v, "{h}");
    }
    assert!(r.headers.get("access-control-allow-origin").is_none());

    // a download that stopped goes on where it was
    let r = call(&t.public, "GET", &p, &[("range", "bytes=3000000-")], vec![]).await;
    assert_eq!(r.status, 206);
    assert!(r.body == body[3_000_000..]);
    assert!(r.headers.contains_key("content-disposition"));
    // HEAD (asked first by some programs) names the size and sends nothing
    let r = call(&t.public, "HEAD", &p, &[], vec![]).await;
    assert_eq!(r.status, 200);
    assert_eq!(r.headers["content-length"], body.len().to_string().as_str());
    assert!(r.body.is_empty());
}

#[tokio::test]
async fn off_until_the_admin_allows_it_and_off_again_at_once() {
    let t = setup();
    // every other right, and a workspace made without naming rights: still off
    let ws = t.workspace("A", all_rights()).await;
    let plain = t.workspace("B", Value::Null).await;
    for w in [&ws, &plain] {
        let r = post(&t, w, "name=a.pdf", pdf(100)).await;
        assert_eq!(r.status, 403, "{}", r.text());
        assert!(r.text().contains("admin"));
    }
    assert!(on_disk(&t).is_empty());
    let who = t.api(&ws, "GET", "/v1/whoami", vec![]).await.json();
    assert_eq!(who["rights"]["raw"], false);
    assert_eq!(
        (who["raw_max_mb"].as_i64(), who["raw_max_hours"].as_i64()),
        (Some(200), Some(168))
    );

    let uri = format!("/admin/api/workspaces/{}", ws.0);
    assert_eq!(
        t.adm("PATCH", &uri, json!({"rights": raw_rights()}))
            .await
            .status,
        200
    );
    let r = post(&t, &ws, "name=a.pdf", pdf(100)).await;
    assert_eq!(r.status, 201, "{}", r.text());
    let p = path(&r);
    assert_eq!(get(&t, &p).await.status, 200);
    // the admin takes it back (an admin page that does not know the right sends none): its links stop too
    assert_eq!(
        t.adm("PATCH", &uri, json!({"rights": all_rights()}))
            .await
            .status,
        200
    );
    assert_eq!(get(&t, &p).await.status, 404);
    assert_eq!(post(&t, &ws, "name=a.pdf", pdf(100)).await.status, 403);
}

#[tokio::test]
async fn ends_after_its_hours_and_when_stopped() {
    let t = setup();
    let ws = t.workspace("A", raw_rights()).await;
    for bad in [
        "hours=0",
        "hours=169",
        "hours=-1",
        "hours=9223372036854775807",
    ] {
        let r = post(&t, &ws, &format!("name=a.pdf&{bad}"), pdf(100)).await;
        assert_eq!(r.status, 422, "{bad}");
    }
    let left = |r: &Resp| {
        let e = chrono::DateTime::parse_from_rfc3339(r.json()["expires_at"].as_str().unwrap());
        (e.unwrap().to_utc() - chrono::Utc::now()).num_minutes()
    };
    let r = post(&t, &ws, "name=a.pdf&hours=168", pdf(100)).await;
    assert!((167 * 60 + 58..=168 * 60).contains(&left(&r)));
    // the right to make files permanent changes nothing here
    let r = post(&t, &ws, "name=a.pdf&permanent=1", pdf(100)).await;
    assert!(
        (23 * 60 + 58..=24 * 60).contains(&left(&r)),
        "24 hours unless told"
    );
    let (id, p) = (r.json()["id"].as_str().unwrap().to_string(), path(&r));

    // it cannot be kept longer, swapped or given a preview
    let u = format!("/v1/files/{id}");
    let r = t.api(&ws, "PATCH", &u, br#"{"days": 30}"#.to_vec()).await;
    assert_eq!(r.status, 409, "{}", r.text());
    assert_eq!(t.api(&ws, "PUT", &u, vector_blob()).await.status, 409);
    let r = t
        .api(
            &ws,
            "PUT",
            &format!("{u}/preview"),
            br#"{"kind": "pdf"}"#.to_vec(),
        )
        .await;
    assert_eq!(r.status, 409);

    // the end counts at the request, before any clean-up ran
    set_end(&t, &id, "2026-01-01T00:00:00Z");
    assert_eq!(get(&t, &p).await.status, 410);
    assert!(on_disk(&t).contains(&id));
    orch_publish::sweep::sweep(&t.st).await;
    assert!(!on_disk(&t).contains(&id));
    assert_eq!(get(&t, &p).await.status, 404);

    // stopped by its workspace, never by another one
    let r = post(&t, &ws, "name=b.pdf", pdf(100)).await;
    let (id, p) = (r.json()["id"].as_str().unwrap().to_string(), path(&r));
    let other = t.workspace("B", raw_rights()).await;
    let u = format!("/v1/files/{id}");
    assert_eq!(t.api(&other, "DELETE", &u, vec![]).await.status, 404);
    assert_eq!(get(&t, &p).await.status, 200);
    assert_eq!(t.api(&ws, "DELETE", &u, vec![]).await.status, 204);
    assert_eq!(get(&t, &p).await.status, 404);
    assert!(!on_disk(&t).contains(&id));
}

#[tokio::test]
async fn plain_and_encrypted_files_keep_to_their_own_addresses() {
    let t = setup();
    let ws = t.workspace("A", raw_rights()).await;
    let r = post(&t, &ws, "name=a.pdf", pdf(100)).await;
    let (raw, p) = (r.json()["id"].as_str().unwrap().to_string(), path(&r));
    let r = t.api(&ws, "POST", "/v1/files", vector_blob()).await;
    let enc = r.json()["id"].as_str().unwrap().to_string();
    for u in ["", "/blob", "/meta", "/preview.jpg"] {
        assert_eq!(get(&t, &format!("/f/{raw}{u}")).await.status, 404, "{u}");
    }
    for u in [
        format!("/d/{enc}/a.pdf"),
        format!("/d/{raw}/b.pdf"),
        format!("/d/{raw}/"),
        format!("/d/{raw}"),
        format!("{p}/x"),
    ] {
        assert_eq!(get(&t, &u).await.status, 404, "{u}");
    }
    // the lists say which is which
    let items = t.api(&ws, "GET", "/v1/files", vec![]).await.json()["items"].clone();
    let of = |id: &str| {
        let v = items.as_array().unwrap();
        v.iter().find(|i| i["id"] == id).unwrap().clone()
    };
    assert_eq!(of(&raw)["raw"], true);
    assert_eq!(of(&raw)["name"], "a.pdf");
    assert_eq!(of(&raw)["url"], format!("https://publish.test{p}"));
    assert!(of(&enc).get("raw").is_none() && of(&enc).get("url").is_none());
    let adm = t.adm("GET", "/admin/api/files", Value::Null).await;
    assert!(
        !adm.text().contains("a.pdf"),
        "the admin list names no file and gives no address"
    );
}

#[tokio::test]
async fn size_name_and_length_are_checked_before_the_body() {
    let t = setup_with(|c| c.raw_max_mb = 1);
    let ws = t.workspace("A", raw_rights()).await;
    assert_eq!(post(&t, &ws, "name=a.pdf", pdf(MB)).await.status, 201);
    assert_eq!(post(&t, &ws, "name=a.pdf", pdf(MB + 1)).await.status, 413);
    assert_eq!(post(&t, &ws, "name=a.pdf", vec![]).await.status, 422);
    for bad in ["..%2Fa.pdf", ".env", "a%0Ab.pdf", "", "a%5Cb.pdf"] {
        assert_eq!(
            post(&t, &ws, &format!("name={bad}"), pdf(9)).await.status,
            422,
            "{bad}"
        );
    }
    // no announced size, and sizes that are not true
    let r = t.api(&ws, "POST", "/v1/files/raw?name=a.pdf", pdf(9)).await;
    assert_eq!(r.status, 411);
    for said in ["8", "10"] {
        let auth = format!("Bearer {}", ws.1);
        let h = [
            ("x-orch-workspace", ws.0.as_str()),
            ("authorization", &auth),
            ("content-length", said),
        ];
        let r = call(&t.public, "POST", "/v1/files/raw?name=a.pdf", &h, pdf(9)).await;
        assert_eq!(r.status, 422, "{said}");
    }
    assert_eq!(on_disk(&t).len(), 1, "only the first one was kept");
}

/// An upload whose body comes in by hand.
async fn open_upload(
    t: &T,
    ws: &(String, String),
    len: usize,
) -> (
    tokio::sync::mpsc::Sender<Bytes>,
    tokio::task::JoinHandle<axum::http::StatusCode>,
) {
    let (tx, rx) = tokio::sync::mpsc::channel::<Bytes>(1);
    let stream = futures_stream(rx);
    let req = Request::builder()
        .method("POST")
        .uri("/v1/files/raw?name=big.pdf")
        .header("x-orch-workspace", &ws.0)
        .header("authorization", format!("Bearer {}", ws.1))
        .header("content-length", len)
        .body(Body::new(stream))
        .unwrap();
    let r = t.public.clone();
    let h = tokio::spawn(async move { r.oneshot(req).await.unwrap().status() });
    (tx, h)
}

struct Chunks(tokio::sync::mpsc::Receiver<Bytes>);
fn futures_stream(rx: tokio::sync::mpsc::Receiver<Bytes>) -> Chunks {
    Chunks(rx)
}
impl http_body::Body for Chunks {
    type Data = Bytes;
    type Error = std::io::Error;
    fn poll_frame(
        mut self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
    ) -> std::task::Poll<Option<Result<http_body::Frame<Bytes>, std::io::Error>>> {
        self.0
            .poll_recv(cx)
            .map(|o| o.map(|b| Ok(http_body::Frame::data(b))))
    }
}

async fn until(what: &str, f: impl Fn() -> bool) {
    for _ in 0..500 {
        if f() {
            return;
        }
        tokio::time::sleep(std::time::Duration::from_millis(10)).await;
    }
    panic!("never happened: {what}");
}

#[tokio::test]
async fn a_running_upload_holds_its_quota_and_leaves_nothing_when_it_breaks_off() {
    let t = setup_with(|c| {
        c.workspace_max_mb = 1;
        c.uploads_per_workspace = 3;
        // the one turn for bodies held in memory stays free for others while a plain file comes in
        c.uploads_at_once = 1;
        c.upload_wait_ms = 100;
    });
    let ws = t.workspace("A", raw_rights()).await;
    let len = 700 * 1024;
    let parts = || on_disk(&t).iter().filter(|n| n.ends_with(".part")).count();
    let (tx, first) = open_upload(&t, &ws, len).await;
    tx.send(Bytes::from(vec![1u8; 100_000])).await.unwrap();
    until("a part file", || parts() == 1).await;
    // most of the first body is still on its way, yet its whole size counts, for encrypted files too
    assert_eq!(post(&t, &ws, "name=b.pdf", pdf(len)).await.status, 507);
    let mut enc = b"OPF1".to_vec();
    enc.resize(len, 7);
    assert_eq!(t.api(&ws, "POST", "/v1/files", enc).await.status, 507);
    assert_eq!(
        t.api(&ws, "POST", "/v1/files", vector_blob()).await.status,
        201
    );
    // the sender goes away: no file, no claim
    first.abort();
    until("the part file is gone", || parts() == 0).await;
    assert!(t.st.raw_reserved.lock().unwrap().is_empty());
    assert_eq!(post(&t, &ws, "name=b.pdf", pdf(len)).await.status, 201);
    assert_eq!(post(&t, &ws, "name=c.pdf", pdf(len)).await.status, 507);
}

#[tokio::test]
async fn a_right_or_workspace_taken_away_during_the_upload_stores_nothing() {
    let t = setup();
    for delete in [false, true] {
        let ws = t.workspace("A", raw_rights()).await;
        let (tx, up) = open_upload(&t, &ws, 2000).await;
        tx.send(Bytes::from(vec![1u8; 1000])).await.unwrap();
        until("a part file", || on_disk(&t).len() == 1).await;
        let uri = format!("/admin/api/workspaces/{}", ws.0);
        if delete {
            assert_eq!(t.adm("DELETE", &uri, Value::Null).await.status, 204);
        } else {
            t.adm("PATCH", &uri, json!({"rights": all_rights()})).await;
        }
        tx.send(Bytes::from(vec![1u8; 1000])).await.unwrap();
        drop(tx);
        assert_eq!(up.await.unwrap(), if delete { 401 } else { 403 });
        assert!(on_disk(&t).is_empty());
    }
}

#[tokio::test]
async fn a_restart_removes_what_a_cut_off_upload_left() {
    let dir = tempfile::tempdir().unwrap();
    std::fs::create_dir_all(dir.path().join("files")).unwrap();
    std::fs::write(dir.path().join("files/abc.part"), b"half").unwrap();
    std::fs::write(dir.path().join("files/f_keep"), b"OPF1").unwrap();
    let cfg = orch_publish::Config::new(dir.path().to_path_buf(), ADMIN.into());
    let _st = orch_publish::new_state(cfg).unwrap();
    assert!(!dir.path().join("files/abc.part").exists());
    assert!(dir.path().join("files/f_keep").exists());
}
