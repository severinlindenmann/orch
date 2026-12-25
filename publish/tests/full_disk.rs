//! ORCH-5028: a write that stops halfway (own test binary: it limits the size of every file this process writes).
#![cfg(unix)]
mod common;
use common::*;

#[tokio::test]
async fn an_upload_cut_off_halfway_leaves_nothing_and_a_replace_keeps_the_old_content() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let r = t.api(&ws, "POST", "/v1/files?days=7", vector_blob()).await;
    assert_eq!(r.status, 201, "{}", r.text());
    let id = r.json()["id"].as_str().unwrap().to_string();
    let mut big = b"OPF1".to_vec();
    big.resize(8 << 20, 7);
    // the write gets 4 MB in, then fails like a full disk (the signal is ignored, so it is an error)
    unsafe {
        libc::signal(libc::SIGXFSZ, libc::SIG_IGN);
        let mut l: libc::rlimit = std::mem::zeroed();
        assert_eq!(libc::getrlimit(libc::RLIMIT_FSIZE, &mut l), 0);
        l.rlim_cur = 4 << 20;
        assert_eq!(libc::setrlimit(libc::RLIMIT_FSIZE, &l), 0);
    }
    let r = t.api(&ws, "POST", "/v1/files?days=7", big.clone()).await;
    assert_eq!(r.status, 500, "{}", r.text());
    let r = t.api(&ws, "PUT", &format!("/v1/files/{id}"), big).await;
    assert_eq!(r.status, 500, "{}", r.text());
    let left: Vec<_> = std::fs::read_dir(t.dir.path().join("files"))
        .unwrap()
        .map(|e| e.unwrap().file_name().into_string().unwrap())
        .collect();
    assert_eq!(left, std::slice::from_ref(&id));
    let r = call(&t.public, "GET", &format!("/f/{id}/blob"), &[], vec![]).await;
    assert_eq!(r.body, vector_blob());
}
