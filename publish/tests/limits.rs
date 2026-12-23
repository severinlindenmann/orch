//! ORCH-4008: one workspace cannot exhaust publish's memory or disk.
mod common;
use axum::body::Body;
use axum::http::Request;
use common::*;
use std::time::Duration;
use tokio::io::AsyncWriteExt;
use tower::ServiceExt;

const STATIC_TOML: &str = "name = \"site\"\nstack = \"static\"\nabout = \"x\"\n";

/// A request whose body sends a few bytes and then stalls until the returned writer is dropped.
async fn stalled(
    ws: &(String, String),
    method: &str,
    uri: &str,
) -> (Request<Body>, tokio::io::DuplexStream) {
    let (mut w, r) = tokio::io::duplex(64);
    // bytes are already waiting; the body then stays open
    w.write_all(b"OPF1").await.unwrap();
    let req = Request::builder()
        .method(method)
        .uri(uri)
        .header("x-orch-workspace", &ws.0)
        .header("authorization", format!("Bearer {}", ws.1))
        .body(Body::from_stream(tokio_util::io::ReaderStream::new(r)))
        .unwrap();
    (req, w)
}

fn reading(t: &T, ws: &str) -> usize {
    t.st.uploading.lock().unwrap().get(ws).copied().unwrap_or(0)
}

async fn until(f: impl Fn() -> bool) {
    for _ in 0..200 {
        if f() {
            return;
        }
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
    panic!("condition never came true");
}

fn blob(len: usize) -> Vec<u8> {
    let mut b = vector_blob();
    b.resize(len.max(b.len()), 7);
    b
}

#[tokio::test]
async fn file_count_quota_refuses_the_extra_file() {
    let t = setup_with(|c| c.workspace_max_files = 2);
    let ws = t.workspace("A", basic_rights()).await;
    let other = t.workspace("B", basic_rights()).await;
    let a = t.api(&ws, "POST", "/v1/files", vector_blob()).await;
    assert_eq!(a.status, 201, "{}", a.text());
    assert_eq!(
        t.api(&ws, "POST", "/v1/files", vector_blob()).await.status,
        201
    );
    let r = t.api(&ws, "POST", "/v1/files", vector_blob()).await;
    assert_eq!(r.status, 507, "{}", r.text());
    assert_eq!(r.json()["error"], "quota_exceeded", "{}", r.text());
    // no stray blob was written
    assert_eq!(
        std::fs::read_dir(t.dir.path().join("files"))
            .unwrap()
            .count(),
        2
    );
    // another workspace is not touched
    assert_eq!(
        t.api(&other, "POST", "/v1/files", vector_blob())
            .await
            .status,
        201
    );
    // a delete makes room again
    let id = a.json()["id"].as_str().unwrap().to_string();
    assert_eq!(
        t.api(&ws, "DELETE", &format!("/v1/files/{id}"), vec![])
            .await
            .status,
        204
    );
    assert_eq!(
        t.api(&ws, "POST", "/v1/files", vector_blob()).await.status,
        201
    );
}

#[tokio::test]
async fn file_byte_quota_counts_stored_bytes_not_the_claimed_size() {
    let t = setup_with(|c| c.workspace_max_mb = 1);
    let ws = t.workspace("A", basic_rights()).await;
    let half = 600 * 1024;
    // a claimed size of 0 does not hide the stored bytes
    let a = t.api(&ws, "POST", "/v1/files?size=0", blob(half)).await;
    assert_eq!(a.status, 201, "{}", a.text());
    let r = t.api(&ws, "POST", "/v1/files?size=0", blob(half)).await;
    assert_eq!(r.status, 507, "{}", r.text());
    // an announced length over the quota is refused before the body is read
    let id = a.json()["id"].as_str().unwrap().to_string();
    let auth = format!("Bearer {}", ws.1);
    let len = (2 * 1024 * 1024).to_string();
    let early = call(
        &t.public,
        "POST",
        "/v1/files",
        &[
            ("x-orch-workspace", &ws.0),
            ("authorization", &auth),
            ("content-length", &len),
        ],
        vec![],
    )
    .await;
    assert_eq!(early.status, 507, "{}", early.text());
    // a replace counts the new size in place of the old one
    let small = t
        .api(&ws, "PUT", &format!("/v1/files/{id}"), blob(100))
        .await;
    assert_eq!(small.status, 200, "{}", small.text());
    let big = t
        .api(
            &ws,
            "PUT",
            &format!("/v1/files/{id}"),
            blob(1024 * 1024 + 10),
        )
        .await;
    assert_eq!(big.status, 507, "{}", big.text());
    assert_eq!(
        t.api(&ws, "POST", "/v1/files", blob(half)).await.status,
        201
    );
}

#[tokio::test]
async fn upload_turns_are_capped_per_server_and_per_workspace() {
    let t = setup_with(|c| {
        c.uploads_at_once = 2;
        c.upload_wait_ms = 200;
    });
    // the default share: one upload per workspace, so one workspace never holds every turn
    assert_eq!(t.st.cfg.uploads_per_workspace, 1);
    let a = t.workspace("A", basic_rights()).await;
    let b = t.workspace("B", basic_rights()).await;
    let c = t.workspace("C", basic_rights()).await;
    // A holds one turn; its second upload is refused at once, before its body is read
    let (ra, wa) = stalled(&a, "POST", "/v1/files").await;
    let ha = tokio::spawn(t.public.clone().oneshot(ra));
    until(|| reading(&t, &a.0) == 1).await;
    let r = t.api(&a, "POST", "/v1/files", vector_blob()).await;
    assert_eq!(r.status, 429, "{}", r.text());
    assert_eq!(t.st.uploads.available_permits(), 1);
    // B takes the other turn
    let (rb, wb) = stalled(&b, "POST", "/v1/files").await;
    let hb = tokio::spawn(t.public.clone().oneshot(rb));
    until(|| reading(&t, &b.0) == 1).await;
    assert_eq!(t.st.uploads.available_permits(), 0);
    // C waits for a turn, then hears "busy" (nothing of its body held)
    let r = t.api(&c, "POST", "/v1/files", vector_blob()).await;
    assert_eq!(r.status, 503, "{}", r.text());
    assert_eq!(reading(&t, &c.0), 0);
    // ended uploads give every turn back
    drop((wa, wb));
    for h in [ha, hb] {
        let _ = h.await;
    }
    until(|| t.st.uploading.lock().unwrap().is_empty()).await;
    assert_eq!(t.st.uploads.available_permits(), 2);
    assert_eq!(
        t.api(&c, "POST", "/v1/files", vector_blob()).await.status,
        201
    );
}

#[tokio::test]
async fn a_slow_sender_under_the_idle_limit_is_dropped_after_the_grace_time() {
    // the attack: a byte now and then, always inside the idle limit, to hold a turn for the whole total limit
    let t = setup_with(|c| {
        c.uploads_at_once = 1;
        c.upload_idle_secs = 5;
        c.upload_grace_secs = 1;
        c.upload_min_kbps = 32;
    });
    let a = t.workspace("A", basic_rights()).await;
    let b = t.workspace("B", basic_rights()).await;
    let (req, mut w) = stalled(&a, "POST", "/v1/files").await;
    let h = tokio::spawn(t.public.clone().oneshot(req));
    let feeder = tokio::spawn(async move {
        for _ in 0..40 {
            tokio::time::sleep(Duration::from_millis(250)).await;
            if w.write_all(b"x").await.is_err() {
                break;
            }
        }
    });
    let started = std::time::Instant::now();
    let r = tokio::time::timeout(Duration::from_secs(4), h)
        .await
        .expect("a trickling upload kept its turn")
        .unwrap()
        .unwrap();
    assert_eq!(r.status(), 408);
    // past the 1 s grace time, long before the 5 s idle limit or the total limit
    assert!(started.elapsed() < Duration::from_secs(4));
    feeder.abort();
    until(|| t.st.uploading.lock().unwrap().is_empty()).await;
    assert_eq!(t.st.uploads.available_permits(), 1);
    // the turn is free again: another workspace uploads
    assert_eq!(
        t.api(&b, "POST", "/v1/files", vector_blob()).await.status,
        201
    );
}

#[tokio::test]
async fn a_fast_sender_with_a_pause_passes_the_speed_floor() {
    let t = setup_with(|c| {
        c.upload_grace_secs = 1;
        c.upload_min_kbps = 32;
    });
    let a = t.workspace("A", basic_rights()).await;
    let (mut w, r) = tokio::io::duplex(64 * 1024);
    let req = Request::builder()
        .method("POST")
        .uri("/v1/files")
        .header("x-orch-workspace", &a.0)
        .header("authorization", format!("Bearer {}", a.1))
        .body(Body::from_stream(tokio_util::io::ReaderStream::new(r)))
        .unwrap();
    let h = tokio::spawn(t.public.clone().oneshot(req));
    // a burst of 256 KB, a pause past the grace time (still above 32 KB/s on average), then the rest
    let data = blob(320 * 1024);
    w.write_all(&data[..256 * 1024]).await.unwrap();
    tokio::time::sleep(Duration::from_millis(1500)).await;
    w.write_all(&data[256 * 1024..]).await.unwrap();
    drop(w);
    let r = h.await.unwrap().unwrap();
    assert_eq!(r.status(), 201);
}

#[tokio::test]
async fn the_speed_floor_can_be_turned_off_for_slow_uplinks() {
    let t = setup_with(|c| {
        c.upload_grace_secs = 1;
        c.upload_min_kbps = 0;
        c.upload_idle_secs = 5;
    });
    let a = t.workspace("A", basic_rights()).await;
    let (req, mut w) = stalled(&a, "POST", "/v1/files").await;
    let h = tokio::spawn(t.public.clone().oneshot(req));
    // slow but steady for over a second, then done: no 408 (the body is not a valid blob, so 4xx other than 408)
    for _ in 0..6 {
        tokio::time::sleep(Duration::from_millis(200)).await;
        w.write_all(b"x").await.unwrap();
    }
    drop(w);
    let r = h.await.unwrap().unwrap();
    assert_ne!(r.status(), 408);
}

#[tokio::test]
async fn a_stalled_upload_gives_its_turn_back() {
    let t = setup_with(|c| {
        c.uploads_at_once = 1;
        c.upload_secs = 1;
    });
    let a = t.workspace("A", basic_rights()).await;
    let (req, _w) = stalled(&a, "POST", "/v1/files").await;
    let r = t.public.clone().oneshot(req).await.unwrap();
    assert_eq!(r.status(), 408);
    assert_eq!(t.st.uploads.available_permits(), 1);
    assert!(t.st.uploading.lock().unwrap().is_empty());
}

/// ORCH-5204: a file on its way in is on the disk, not in memory, and gone when it does not arrive whole.
#[tokio::test]
async fn an_encrypted_upload_goes_to_the_disk_as_it_comes_in() {
    let t = setup();
    let a = t.workspace("A", basic_rights()).await;
    let old = t.api(&a, "POST", "/v1/files", vector_blob()).await;
    let id = old.json()["id"].as_str().unwrap().to_string();
    let dir = t.dir.path().join("files");
    let parts = || {
        std::fs::read_dir(&dir)
            .unwrap()
            .flatten()
            .filter(|e| e.file_name().to_string_lossy().ends_with(".part"))
            .count()
    };
    for (method, uri) in [
        ("POST", "/v1/files".to_string()),
        ("PUT", format!("/v1/files/{id}")),
    ] {
        let (req, w) = stalled(&a, method, &uri).await;
        let h = tokio::spawn(t.public.clone().oneshot(req));
        until(|| parts() == 1).await;
        drop(w); // 4 bytes only: not a whole file
        assert_eq!(h.await.unwrap().unwrap().status(), 400, "{method}");
        assert_eq!(parts(), 0, "{method}");
    }
    // the sender goes away: the request is dropped in the middle
    let (req, _w) = stalled(&a, "POST", "/v1/files").await;
    let h = tokio::spawn(t.public.clone().oneshot(req));
    until(|| parts() == 1).await;
    h.abort();
    until(|| parts() == 0).await;
    assert_eq!(std::fs::read(dir.join(&id)).unwrap(), vector_blob());
}

/// ORCH-5204: `upload_secs` is for 100 MB; a bigger file gets as much more time.
#[tokio::test]
async fn a_bigger_file_gets_more_time_at_the_same_pace() {
    let t = setup_with(|c| c.upload_secs = 900);
    let mb = 1024 * 1024;
    let time = |n| orch_publish::api::upload_time(&t.st, n);
    assert_eq!(time(10 * mb), 900);
    assert_eq!(time(100 * mb), 900);
    assert_eq!(time(500 * mb), 4500);
}

#[tokio::test]
async fn app_deploy_place_is_taken_before_the_bundle_is_read() {
    let t = setup();
    let a = t.workspace("A", basic_rights()).await;
    let (req, w) = stalled(&a, "PUT", "/v1/apps/site").await;
    let h = tokio::spawn(t.public.clone().oneshot(req));
    until(|| t.st.deploys.lock().unwrap().contains(&a.0)).await;
    // a second bundle of the same workspace is refused without reading it
    let r = t
        .api(
            &a,
            "PUT",
            "/v1/apps/site2",
            bundle(&[("app.toml", STATIC_TOML)]),
        )
        .await;
    assert_eq!(r.status, 429, "{}", r.text());
    assert_eq!(reading(&t, &a.0), 1);
    drop(w);
    let _ = h.await;
    until(|| t.st.deploys.lock().unwrap().is_empty()).await;
    assert!(t.st.uploading.lock().unwrap().is_empty());
}

#[tokio::test]
async fn app_count_quota_refuses_a_new_app_but_not_a_redeploy() {
    let t = setup_with(|c| c.workspace_max_apps = 1);
    let a = t.workspace("A", basic_rights()).await;
    let files = [("app.toml", STATIC_TOML), ("index.html", "x")];
    let r = t.api(&a, "PUT", "/v1/apps/site", bundle(&files)).await;
    assert_eq!(r.status, 200, "{}", r.text());
    let r = t.api(&a, "PUT", "/v1/apps/site2", bundle(&files)).await;
    assert_eq!(r.status, 507, "{}", r.text());
    assert_eq!(r.json()["error"], "quota_exceeded");
    let r = t.api(&a, "PUT", "/v1/apps/site", bundle(&files)).await;
    assert_eq!(r.status, 200, "{}", r.text());
}

#[tokio::test]
async fn app_name_locks_do_not_pile_up() {
    let t = setup();
    let a = t.workspace("A", basic_rights()).await;
    for i in 0..20 {
        let r = t
            .api(
                &a,
                "PUT",
                &format!("/v1/apps/junk{i}"),
                b"not a bundle".to_vec(),
            )
            .await;
        assert!(r.status.is_client_error(), "{}", r.text());
    }
    assert!(t.st.app_names.lock().unwrap().is_empty());
    // a held name stays until its last user is done
    let one = orch_publish::apps::name_lock(&t.st, "held");
    let two = orch_publish::apps::name_lock(&t.st, "held");
    drop(one);
    assert_eq!(t.st.app_names.lock().unwrap().len(), 1);
    drop(two);
    assert!(t.st.app_names.lock().unwrap().is_empty());
}

#[tokio::test]
async fn an_upload_sending_nothing_is_ended_long_before_the_total_limit() {
    let t = setup_with(|c| {
        c.uploads_at_once = 1;
        c.upload_idle_secs = 1;
    });
    let a = t.workspace("A", basic_rights()).await;
    let (req, _w) = stalled(&a, "POST", "/v1/files").await;
    let started = std::time::Instant::now();
    let r = t.public.clone().oneshot(req).await.unwrap();
    assert_eq!(r.status(), 408);
    assert!(started.elapsed() < Duration::from_secs(10));
    assert_eq!(t.st.uploads.available_permits(), 1);
}

#[tokio::test]
async fn a_request_cancelled_while_waiting_for_its_turn_gives_its_place_back() {
    let t = setup_with(|c| {
        c.uploads_at_once = 1;
        c.upload_wait_ms = 30_000;
    });
    let a = t.workspace("A", basic_rights()).await;
    let b = t.workspace("B", basic_rights()).await;
    let (ra, wa) = stalled(&a, "POST", "/v1/files").await;
    let ha = tokio::spawn(t.public.clone().oneshot(ra));
    until(|| reading(&t, &a.0) == 1).await;
    // B waits for the one turn, then its client goes away (the request future is dropped)
    for _ in 0..3 {
        let (rb, _wb) = stalled(&b, "POST", "/v1/files").await;
        let hb = tokio::spawn(t.public.clone().oneshot(rb));
        until(|| reading(&t, &b.0) == 1).await;
        hb.abort();
        let _ = hb.await;
        assert_eq!(reading(&t, &b.0), 0);
    }
    drop(wa);
    let _ = ha.await;
    assert_eq!(
        t.api(&b, "POST", "/v1/files", vector_blob()).await.status,
        201
    );
}
