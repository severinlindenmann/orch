mod common;
use common::*;

#[tokio::test]
async fn files_upload_list_blob_delete() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let blob = vector_blob();
    let r = t.api(&ws, "POST", "/v1/files?days=7", blob.clone()).await;
    assert_eq!(r.status, 201, "{}", r.text());
    let j = r.json();
    let id = j["id"].as_str().unwrap().to_string();
    assert!(id.starts_with("f_") && id.len() == 18);
    assert_eq!(j["url"], format!("https://publish.test/f/{id}"));
    assert_eq!(j["size"], blob.len());
    assert!(j["expires_at"].as_str().unwrap().ends_with('Z'));

    let l = t.api(&ws, "GET", "/v1/files", vec![]).await.json();
    assert_eq!(l["items"][0]["id"], id.as_str());
    assert!(l["next"].is_null());

    // public blob is the exact ciphertext
    let b = call(&t.public, "GET", &format!("/f/{id}/blob"), &[], vec![]).await;
    assert_eq!(b.status, 200);
    assert_eq!(b.body, blob);
    assert_eq!(b.headers["content-type"], "application/octet-stream");
    assert_eq!(b.headers["content-length"], blob.len().to_string().as_str());
    assert_eq!(b.headers["x-content-type-options"], "nosniff");
    // ORCH-4143: the relay web app's page frame may read the ciphertext (no cookies, nothing else opened)
    assert_eq!(b.headers["access-control-allow-origin"], "*");
    assert!(b.headers.get("access-control-allow-credentials").is_none());
    assert_eq!(
        b.headers["x-orch-expires-at"],
        j["expires_at"].as_str().unwrap()
    );

    let d = t
        .api(&ws, "DELETE", &format!("/v1/files/{id}"), vec![])
        .await;
    assert_eq!(d.status, 204);
    assert_eq!(
        call(&t.public, "GET", &format!("/f/{id}/blob"), &[], vec![])
            .await
            .status,
        404
    );
    assert!(!t.dir.path().join("files").join(&id).exists());
}

#[tokio::test]
async fn files_page_has_security_headers() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let id = t.api(&ws, "POST", "/v1/files", vector_blob()).await.json()["id"]
        .as_str()
        .unwrap()
        .to_string();
    let p = call(&t.public, "GET", &format!("/f/{id}"), &[], vec![]).await;
    assert_eq!(p.status, 200);
    assert_eq!(p.headers["x-frame-options"], "DENY");
    assert_eq!(p.headers["referrer-policy"], "no-referrer");
    let csp = p.headers["content-security-policy"].to_str().unwrap();
    assert!(
        csp.contains("default-src 'none'")
            && csp.contains("frame-ancestors 'none'")
            && csp.contains("script-src 'self'")
    );
    assert!(p.text().contains("/_/file.js"));
    assert_eq!(
        call(&t.public, "GET", "/_/file.js", &[], vec![])
            .await
            .status,
        200
    );
    assert_eq!(
        call(&t.public, "GET", "/_/style.css", &[], vec![])
            .await
            .status,
        200
    );
}

#[tokio::test]
async fn files_permanent_needs_right() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let r = t
        .api(&ws, "POST", "/v1/files?permanent=1", vector_blob())
        .await;
    assert_eq!(r.status, 403);
    assert_eq!(r.json()["error"], "forbidden");
    let ws2 = t.workspace("B", all_rights()).await;
    let r = t
        .api(&ws2, "POST", "/v1/files?permanent=1", vector_blob())
        .await;
    assert_eq!(r.status, 201);
    assert!(r.json()["expires_at"].is_null());
}

#[tokio::test]
async fn files_days_and_blob_checks() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    assert_eq!(
        t.api(&ws, "POST", "/v1/files?days=91", vector_blob())
            .await
            .status,
        422
    );
    assert_eq!(
        t.api(&ws, "POST", "/v1/files?days=0", vector_blob())
            .await
            .status,
        422
    );
    assert_eq!(
        t.api(&ws, "POST", "/v1/files?days=90", vector_blob())
            .await
            .status,
        201
    );
    let r = t
        .api(
            &ws,
            "POST",
            "/v1/files",
            b"not a blob at all, but long enough to pass 32".to_vec(),
        )
        .await;
    assert_eq!(r.status, 422);
    assert_eq!(r.json()["error"], "invalid");
}

/// ORCH-5321: a file in pieces is taken like the older format, `whoami` says so, the page gets its worker, and the
/// room for the pieces' own bytes comes on top of the biggest file.
#[tokio::test]
async fn files_in_pieces_are_taken_and_the_page_has_its_worker() {
    let t = setup_with(|c| c.max_file_mb = 1);
    let ws = t.workspace("A", basic_rights()).await;
    let who = t.api(&ws, "GET", "/v1/whoami", vec![]).await.json();
    assert_eq!(who["file_formats"], serde_json::json!(["OPF1", "OPF2"]));
    let mut most = b"OPF2".to_vec();
    most.resize(68 + 65536 + 16 + 1024 * 1024 + 16, 1); // the longest header, 1 MB in one piece
    let r = t.api(&ws, "POST", "/v1/files", most.clone()).await;
    assert_eq!(r.status, 201, "{}", r.text());
    most.push(1);
    assert_eq!(t.api(&ws, "POST", "/v1/files", most).await.status, 413);
    let mut other = b"OPF3".to_vec();
    other.resize(100, 1);
    assert_eq!(t.api(&ws, "POST", "/v1/files", other).await.status, 422);

    let id = r.json()["id"].as_str().unwrap().to_string();
    let page = call(&t.public, "GET", &format!("/f/{id}"), &[], vec![]).await;
    let csp = page.headers["content-security-policy"].to_str().unwrap();
    assert!(csp.contains("media-src 'self' blob:;"), "{csp}");
    let w = call(&t.public, "GET", "/f/worker.js", &[], vec![]).await;
    assert_eq!(w.status, 200);
    assert!(w.headers["content-type"]
        .to_str()
        .unwrap()
        .starts_with("text/javascript"));
    assert_eq!(w.headers["cache-control"], "no-cache");
    // its own folder is all it may look after
    assert!(!w.headers.contains_key("service-worker-allowed"));
    for js in [
        w.text(),
        call(&t.public, "GET", "/_/file.js", &[], vec![])
            .await
            .text(),
    ] {
        assert!(
            js.starts_with("// The file format in pieces"),
            "the piece reader comes first"
        );
    }
}

#[tokio::test]
async fn files_too_large_is_413() {
    let t = setup_with(|c| c.max_file_mb = 0);
    let ws = t.workspace("A", basic_rights()).await;
    let mut big = b"OPF1".to_vec();
    big.resize(64 * 1024 + 85, 1);
    let r = t.api(&ws, "POST", "/v1/files", big).await;
    assert_eq!(r.status, 413);
    assert_eq!(r.json()["error"], "too_large");
}

#[tokio::test]
async fn files_other_workspace_sees_404() {
    let t = setup();
    let a = t.workspace("A", basic_rights()).await;
    let b = t.workspace("B", basic_rights()).await;
    let id = t.api(&a, "POST", "/v1/files", vector_blob()).await.json()["id"]
        .as_str()
        .unwrap()
        .to_string();
    assert_eq!(
        t.api(&b, "DELETE", &format!("/v1/files/{id}"), vec![])
            .await
            .status,
        404
    );
    assert_eq!(
        t.api(&b, "GET", "/v1/files", vec![]).await.json()["items"]
            .as_array()
            .unwrap()
            .len(),
        0
    );
}

#[tokio::test]
async fn files_expired_is_410_and_sweep_removes() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let id = t.api(&ws, "POST", "/v1/files", vector_blob()).await.json()["id"]
        .as_str()
        .unwrap()
        .to_string();
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE files SET expires_at='2000-01-01T00:00:00Z'", [])
        .unwrap();
    assert_eq!(
        call(&t.public, "GET", &format!("/f/{id}"), &[], vec![])
            .await
            .status,
        410
    );
    assert_eq!(
        call(&t.public, "GET", &format!("/f/{id}/blob"), &[], vec![])
            .await
            .status,
        410
    );
    orch_publish::sweep::sweep(&t.st).await;
    assert_eq!(
        call(&t.public, "GET", &format!("/f/{id}/blob"), &[], vec![])
            .await
            .status,
        404
    );
    assert!(!t.dir.path().join("files").join(&id).exists());
}

#[tokio::test]
async fn files_list_paging() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    for _ in 0..3 {
        t.api(&ws, "POST", "/v1/files", vector_blob()).await;
    }
    let p1 = t.api(&ws, "GET", "/v1/files?limit=2", vec![]).await.json();
    assert_eq!(p1["items"].as_array().unwrap().len(), 2);
    let next = p1["next"].as_str().unwrap();
    let p2 = t
        .api(
            &ws,
            "GET",
            &format!("/v1/files?limit=2&after={next}"),
            vec![],
        )
        .await
        .json();
    assert_eq!(p2["items"].as_array().unwrap().len(), 1);
    assert!(p2["next"].is_null());
}

#[test]
fn files_vector_decrypts_with_rust_aes_gcm() {
    use aes_gcm::aead::{Aead, KeyInit, Payload};
    use aes_gcm::{Aes256Gcm, Nonce};
    use base64::Engine;
    let v: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../contracts/vectors/publish-blob-v1.json"
        ))
        .unwrap(),
    )
    .unwrap();
    let key = base64::engine::general_purpose::URL_SAFE_NO_PAD
        .decode(v["good"]["key_b64url"].as_str().unwrap())
        .unwrap();
    let blob = vector_blob();
    let c = Aes256Gcm::new_from_slice(&key).unwrap();
    let plain = c
        .decrypt(
            Nonce::from_slice(&blob[4..16]),
            Payload {
                msg: &blob[16..],
                aad: b"OPF1",
            },
        )
        .unwrap();
    let n = u32::from_be_bytes(plain[0..4].try_into().unwrap()) as usize;
    assert_eq!(
        &plain[4..4 + n],
        v["good"]["header_json"].as_str().unwrap().as_bytes()
    );
    assert_eq!(
        &plain[4 + n..],
        v["good"]["content_utf8"].as_str().unwrap().as_bytes()
    );
    let bad = Aes256Gcm::new_from_slice(&[0u8; 32]).unwrap();
    assert!(bad
        .decrypt(
            Nonce::from_slice(&blob[4..16]),
            Payload {
                msg: &blob[16..],
                aad: b"OPF1"
            }
        )
        .is_err());
}

#[tokio::test]
async fn files_note_vector_decrypts_and_the_server_stores_it_opaque() {
    use aes_gcm::aead::{Aead, KeyInit, Payload};
    use aes_gcm::{Aes256Gcm, Nonce};
    use base64::Engine;
    let v: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../contracts/vectors/publish-blob-v1.json"
        ))
        .unwrap(),
    )
    .unwrap();
    let g = &v["good_with_note"];
    let key = base64::engine::general_purpose::URL_SAFE_NO_PAD
        .decode(g["key_b64url"].as_str().unwrap())
        .unwrap();
    let blob: Vec<u8> = (0..g["blob_hex"].as_str().unwrap().len() / 2)
        .map(|i| {
            u8::from_str_radix(&g["blob_hex"].as_str().unwrap()[2 * i..2 * i + 2], 16).unwrap()
        })
        .collect();
    let plain = Aes256Gcm::new_from_slice(&key)
        .unwrap()
        .decrypt(
            Nonce::from_slice(&blob[4..16]),
            Payload {
                msg: &blob[16..],
                aad: b"OPF1",
            },
        )
        .unwrap();
    let n = u32::from_be_bytes(plain[0..4].try_into().unwrap()) as usize;
    assert_eq!(
        &plain[4..4 + n],
        g["header_json"].as_str().unwrap().as_bytes()
    );
    assert!(g["header_json"].as_str().unwrap().contains("\"note\""));
    // the server accepts the blob like any other and never sees the note
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let r = t.api(&ws, "POST", "/v1/files", blob.clone()).await;
    assert_eq!(r.status, 201);
    assert!(!String::from_utf8_lossy(&blob).contains("Anna"));
}

#[tokio::test]
async fn files_page_csp_allows_previews_but_no_inline_or_eval() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let id = t.api(&ws, "POST", "/v1/files", vector_blob()).await.json()["id"]
        .as_str()
        .unwrap()
        .to_string();
    let p = call(&t.public, "GET", &format!("/f/{id}"), &[], vec![]).await;
    let csp = p.headers["content-security-policy"].to_str().unwrap();
    for part in [
        "script-src 'self';",
        "img-src 'self' data: blob: https:",
        "media-src 'self' blob:;",
        "frame-src 'self' blob:",
        "object-src 'none'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ] {
        assert!(csp.contains(part), "{part} missing in {csp}");
    }
    assert!(!csp.contains("unsafe-inline") && !csp.contains("unsafe-eval"));
    // a tab the preview frame opens gets no handle on the file page (ORCH-4145)
    assert_eq!(p.headers["cross-origin-opener-policy"], "same-origin");
    assert!(p.text().contains("href=\"/_/favicon.svg\""));
}

#[tokio::test]
async fn preview_frame_is_sandboxed_and_has_its_own_csp() {
    let t = setup();
    let f = call(&t.public, "GET", "/_/frame.html", &[], vec![]).await;
    assert_eq!(f.status, 200);
    assert!(f.text().contains("<script src=\"/_/frame.js\">"));
    let csp = f.headers["content-security-policy"].to_str().unwrap();
    assert!(csp.starts_with("default-src 'none';"));
    assert!(csp.contains("frame-ancestors 'self'") && csp.contains("form-action 'none'"));
    // opaque origin even if someone frames or opens it without the iframe sandbox attribute; popups (outside links
    // in a new tab), downloads and alert() yes, same origin and top navigation never (ORCH-4145)
    assert!(csp.ends_with(
        "; sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads allow-modals"
    ));
    // embedded maps and videos (https iframes) show inside the page
    assert!(csp.contains("frame-src https:;"));
    // the frame is framed by the file page only, so no X-Frame-Options: DENY here
    assert!(f.headers.get("x-frame-options").is_none());
    assert_eq!(f.headers["referrer-policy"], "no-referrer");
    let js = call(&t.public, "GET", "/_/file.js", &[], vec![])
        .await
        .text();
    // HTML previews: scripts, popups, downloads, modals yes; top navigation / forms never; same origin only
    // on the frame's own address (ORCH-4147, see frame_on_its_own_address_*)
    assert!(js.contains(r#"const FRAME_SANDBOX = "allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads allow-modals""#));
    assert!(js.contains(r#"own ? FRAME_SANDBOX.replace("allow-scripts", "allow-scripts allow-same-origin") : FRAME_SANDBOX"#));
    // only pages that embed something go to the frame address
    assert!(js.contains("const own = FRAME_ORIGIN && embeds(pkg) ? FRAME_ORIGIN : \"\";"));
    assert_eq!(js.matches("allow-same-origin\")").count(), 1);
    for bad in ["allow-top-navigation", "allow-forms"] {
        assert!(!js.contains(bad), "{bad} in file.js");
    }
    for bad in ["allow-same-origin", "allow-top-navigation", "allow-forms"] {
        assert!(!csp.contains(bad), "{bad} in the frame CSP");
    }
    let fj = call(&t.public, "GET", "/_/frame.js", &[], vec![]).await;
    assert_eq!(fj.status, 200);
    let fj = fj.text();
    assert!(fj.contains("e.source !== window.parent"));
    // on the public URL the frame takes the files from its parent window, whatever its origin
    assert!(fj.contains(r#"const PARENT = "";"#));
    // links that leave the folder open in a new tab with no opener
    assert!(fj.contains(r#"a.setAttribute("rel", "noopener noreferrer")"#));
}

#[tokio::test]
async fn favicons_on_public_and_admin() {
    let t = setup();
    for r in [&t.public, &t.admin] {
        let s = call(r, "GET", "/_/favicon.svg", &[], vec![]).await;
        assert_eq!(s.status, 200);
        assert_eq!(s.headers["content-type"], "image/svg+xml");
        assert!(s.text().contains("#60a5fa"), "publish icon is blue");
        let p = call(r, "GET", "/_/apple-touch-icon.png", &[], vec![]).await;
        assert_eq!(p.status, 200);
        assert_eq!(&p.body[1..4], b"PNG");
    }
    let portal = call(&t.admin, "GET", "/admin", &[], vec![]).await.text();
    assert!(portal.contains("rel=\"icon\" href=\"/_/favicon.svg\""));
    let nf = call(&t.public, "GET", "/nope", &[], vec![]).await.text();
    assert!(nf.contains("rel=\"apple-touch-icon\""));
}

fn expire_all(t: &T) {
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE files SET expires_at='2000-01-01T00:00:00Z'", [])
        .unwrap();
}

#[tokio::test]
async fn replace_keeps_id_and_expiry_and_swaps_blob() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let j = t
        .api(&ws, "POST", "/v1/files?days=3", vector_blob())
        .await
        .json();
    let id = j["id"].as_str().unwrap().to_string();
    let mut nb = b"OPF1".to_vec();
    nb.resize(80, 7);
    let r = t
        .api(&ws, "PUT", &format!("/v1/files/{id}"), nb.clone())
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["id"], id.as_str());
    assert_eq!(r.json()["expires_at"], j["expires_at"]);
    let b = call(&t.public, "GET", &format!("/f/{id}/blob"), &[], vec![]).await;
    assert_eq!(b.body, nb);
    let l = t.api(&ws, "GET", "/v1/files", vec![]).await.json();
    assert_eq!(l["items"][0]["size"], 80);
    // same OPF1 check
    let bad = t
        .api(&ws, "PUT", &format!("/v1/files/{id}"), vec![1u8; 64])
        .await;
    assert_eq!(bad.status, 422);
    assert_eq!(
        call(&t.public, "GET", &format!("/f/{id}/blob"), &[], vec![])
            .await
            .body,
        nb
    );
}

#[tokio::test]
async fn replace_only_by_owner_and_never_revives_expired() {
    let t = setup();
    let a = t.workspace("A", basic_rights()).await;
    let b = t.workspace("B", basic_rights()).await;
    let id = t.api(&a, "POST", "/v1/files", vector_blob()).await.json()["id"]
        .as_str()
        .unwrap()
        .to_string();
    let uri = format!("/v1/files/{id}");
    assert_eq!(t.api(&b, "PUT", &uri, vector_blob()).await.status, 404);
    assert_eq!(
        t.api(&b, "PATCH", &uri, br#"{"days":5}"#.to_vec())
            .await
            .status,
        404
    );
    expire_all(&t);
    assert_eq!(t.api(&a, "PUT", &uri, vector_blob()).await.status, 410);
    assert_eq!(
        t.api(&a, "PATCH", &uri, br#"{"days":5}"#.to_vec())
            .await
            .status,
        410
    );
}

#[tokio::test]
async fn replace_too_large_is_413() {
    let t = setup_with(|c| c.max_file_mb = 0);
    let ws = t.workspace("A", basic_rights()).await;
    let id = t.api(&ws, "POST", "/v1/files", vector_blob()).await.json()["id"]
        .as_str()
        .unwrap()
        .to_string();
    let mut big = b"OPF1".to_vec();
    big.resize(64 * 1024 + 85, 1);
    let r = t.api(&ws, "PUT", &format!("/v1/files/{id}"), big).await;
    assert_eq!(r.status, 413);
}

#[tokio::test]
async fn extend_sets_new_expiry_and_checks_days() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let j = t
        .api(&ws, "POST", "/v1/files?days=1", vector_blob())
        .await
        .json();
    let id = j["id"].as_str().unwrap();
    let uri = format!("/v1/files/{id}");
    let r = t.api(&ws, "PATCH", &uri, br#"{"days":30}"#.to_vec()).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert!(r.json()["expires_at"].as_str().unwrap() > j["expires_at"].as_str().unwrap());
    // never shortens
    let r2 = t.api(&ws, "PATCH", &uri, br#"{"days":2}"#.to_vec()).await;
    assert_eq!(r2.json()["expires_at"], r.json()["expires_at"]);
    for body in [&br#"{"days":0}"#[..], br#"{"days":91}"#, b"{}", b"nope"] {
        assert_eq!(t.api(&ws, "PATCH", &uri, body.to_vec()).await.status, 422);
    }
    let l = t.api(&ws, "GET", "/v1/files", vec![]).await.json();
    assert_eq!(l["items"][0]["expires_at"], r.json()["expires_at"]);
    // again and again, also without the permanent right (docs/publish.md, ORCH-4843)
    let r3 = t.api(&ws, "PATCH", &uri, br#"{"days":90}"#.to_vec()).await;
    assert_eq!(r3.status, 200, "{}", r3.text());
    assert!(r3.json()["expires_at"].as_str().unwrap() > r.json()["expires_at"].as_str().unwrap());
}

#[tokio::test]
async fn patch_needs_files_right_and_has_small_body_limit() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let id = t.api(&ws, "POST", "/v1/files", vector_blob()).await.json()["id"]
        .as_str()
        .unwrap()
        .to_string();
    let uri = format!("/v1/files/{id}");
    // PATCH keeps axum's default 2 MB body limit
    let mut big = br#"{"days":5,"x":""#.to_vec();
    big.resize(3 * 1024 * 1024, b'a');
    big.extend_from_slice(b"\"}");
    assert_eq!(t.api(&ws, "PATCH", &uri, big).await.status, 413);
    // a workspace whose files right was removed may not extend
    t.st.db
        .lock()
        .unwrap()
        .execute(
            "UPDATE workspaces SET rights=REPLACE(rights,'\"files\":true','\"files\":false')",
            [],
        )
        .unwrap();
    let r = t.api(&ws, "PATCH", &uri, br#"{"days":5}"#.to_vec()).await;
    assert_eq!(r.status, 403, "{}", r.text());
}

#[tokio::test]
async fn replace_leaves_no_temp_files() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let id = t.api(&ws, "POST", "/v1/files", vector_blob()).await.json()["id"]
        .as_str()
        .unwrap()
        .to_string();
    t.api(&ws, "PUT", &format!("/v1/files/{id}"), vector_blob())
        .await;
    let n = std::fs::read_dir(t.dir.path().join("files"))
        .unwrap()
        .count();
    assert_eq!(n, 1);
}

#[tokio::test]
async fn files_original_size_upload_replace_and_lists() {
    let blob = vector_blob();
    let len = blob.len() as i64;
    for (query, expected) in [
        ("?size=12".to_string(), 12),
        (String::new(), len),
        (format!("?size={}", len + 1), len),
        ("?size=-1".to_string(), len),
        ("?size=0".to_string(), 0),
        (format!("?size={len}"), len),
    ] {
        let t = setup();
        let ws = t.workspace("A", basic_rights()).await;
        let uploaded = t
            .api(&ws, "POST", &format!("/v1/files{query}"), blob.clone())
            .await;
        assert_eq!(uploaded.status, 201);
        let uploaded = uploaded.json();
        assert_eq!(uploaded["size"], expected);
        let id = uploaded["id"].as_str().unwrap();
        for method in ["POST", "PUT"] {
            if method == "PUT" {
                // First change the stored size so replacement must update it again.
                t.api(&ws, "PUT", &format!("/v1/files/{id}?size=1"), blob.clone())
                    .await;
                let replaced = t
                    .api(&ws, "PUT", &format!("/v1/files/{id}{query}"), blob.clone())
                    .await;
                assert_eq!(replaced.status, 200);
                assert_eq!(replaced.json()["size"], expected);
            }
            let list = t.api(&ws, "GET", "/v1/files", vec![]).await.json();
            assert_eq!(list["items"][0]["size"], expected);
            let admin = t
                .adm("GET", "/admin/api/files", serde_json::Value::Null)
                .await
                .json();
            assert_eq!(admin["items"][0]["size"], expected);
        }
    }
}

fn has(hay: &[u8], needle: &[u8]) -> bool {
    hay.windows(needle.len()).any(|w| w == needle)
}

fn every_file(dir: &std::path::Path, out: &mut Vec<std::path::PathBuf>) {
    for e in std::fs::read_dir(dir).unwrap().flatten() {
        let p = e.path();
        if p.is_dir() {
            every_file(&p, out);
        } else {
            out.push(p);
        }
    }
}

/// R5.1: the key lives only in the link fragment. Even a client that sends the whole link (a Referer
/// with `#k=`, which browsers never do) leaves no form of the key in a stored file, body or header.
#[tokio::test]
async fn files_link_key_never_reaches_storage_or_responses() {
    use base64::Engine;
    let v: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../contracts/vectors/publish-blob-v1.json"
        ))
        .unwrap(),
    )
    .unwrap();
    let k = v["good"]["key_b64url"].as_str().unwrap().to_string();
    let raw = base64::engine::general_purpose::URL_SAFE_NO_PAD
        .decode(&k)
        .unwrap();
    let hex: String = raw.iter().map(|b| format!("{b:02x}")).collect();
    let std_b64 = base64::engine::general_purpose::STANDARD.encode(&raw);
    let forms = [
        k.clone().into_bytes(),
        hex.into_bytes(),
        std_b64.into_bytes(),
        raw,
    ];

    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let up = t.api(&ws, "POST", "/v1/files?days=7", vector_blob()).await;
    assert_eq!(up.status, 201, "{}", up.text());
    let id = up.json()["id"].as_str().unwrap().to_string();
    let link = format!("https://publish.test/f/{id}#k={k}");
    let mut seen = vec![up];
    for p in [
        format!("/f/{id}"),
        format!("/f/{id}/blob"),
        format!("/f/{id}/meta"),
    ] {
        let h = [("referer", link.as_str())];
        let r = call(&t.public, "GET", &p, &h, vec![]).await;
        assert_eq!(r.status, 200, "{p}");
        seen.push(r);
    }
    seen.push(t.api(&ws, "GET", "/v1/files", vec![]).await);
    let null = serde_json::Value::Null;
    seen.push(t.adm("GET", "/admin/api/files", null).await);
    for r in &seen {
        for f in &forms {
            assert!(!has(&r.body, f), "a response body holds the key");
            for h in r.headers.values() {
                assert!(!has(h.as_bytes(), f), "a response header holds the key");
            }
        }
    }
    let mut files = vec![];
    every_file(t.dir.path(), &mut files);
    assert!(files.iter().any(|p| p.ends_with(&id)), "the blob is stored");
    for p in files {
        let data = std::fs::read(&p).unwrap();
        for f in &forms {
            assert!(!has(&data, f), "{} holds the key", p.display());
        }
    }
}

fn frame_cfg(c: &mut orch_publish::Config) {
    c.frame_url = Some("https://view.frames.test".into());
}

#[tokio::test]
async fn frame_on_its_own_address_has_its_own_origin_and_nothing_else() {
    let t = setup_with(frame_cfg);
    let h = [("host", "view.frames.test")];
    let f = call(&t.public, "GET", "/_/frame.html", &h, vec![]).await;
    assert_eq!(f.status, 200);
    let body = f.text();
    // the frame script is inline (no script file a page could register as a service worker) and takes the files
    // only from the file page's origin
    assert!(!body.contains("src=\"/_/frame.js\""));
    assert!(body.contains(r#"const PARENT = "https://publish.test";"#));
    assert!(body.contains("e.origin !== PARENT"));
    let csp = f.headers["content-security-policy"].to_str().unwrap();
    assert!(csp.contains("frame-ancestors https://publish.test;"));
    assert!(csp.ends_with(
        "; sandbox allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-downloads allow-modals"
    ));
    assert!(csp.contains("form-action 'none'") && csp.contains("frame-src https:;"));
    assert!(
        !csp.contains("'self' 'unsafe-inline'"),
        "no same-origin scripts on the frame address: {csp}"
    );
    for bad in ["allow-top-navigation", "allow-forms"] {
        assert!(!csp.contains(bad));
    }
    // embedded players see only the frame address as referrer (YouTube refuses embeds without one)
    assert_eq!(
        f.headers["referrer-policy"],
        "strict-origin-when-cross-origin"
    );
    // each load clears what the page before left on the frame address
    assert_eq!(
        f.headers["clear-site-data"],
        "\"cache\", \"cookies\", \"storage\""
    );
    // a frame address on the public address's domain never clears that domain's cookies
    let t2 = setup_with(|c| c.frame_url = Some("https://view.publish.test".into()));
    let f2 = call(
        &t2.public,
        "GET",
        "/_/frame.html",
        &[("host", "view.publish.test")],
        vec![],
    )
    .await;
    assert_eq!(f2.status, 200);
    assert_eq!(f2.headers["clear-site-data"], "\"cache\", \"storage\"");
    assert_eq!(f.headers["cache-control"], "no-store");
    // a port and a trailing dot in Host are the same name
    let p = call(
        &t.public,
        "GET",
        "/_/frame.html",
        &[("host", "VIEW.frames.test.:443")],
        vec![],
    )
    .await;
    assert_eq!(p.status, 200);
}

#[tokio::test]
async fn frame_address_answers_nothing_but_the_frame_page() {
    let t = setup_with(frame_cfg);
    let h = [("host", "view.frames.test")];
    for path in [
        "/",
        "/_/frame.js",
        "/_/file.js",
        "/_/style.css",
        "/f/abc",
        "/f/abc/blob",
        "/v1/files",
        "/health",
        "/a/x/",
        "/_/data.json",
    ] {
        let r = call(&t.public, "GET", path, &h, vec![]).await;
        assert_eq!(r.status, 404, "{path} answered on the frame address");
    }
    // names below the frame address answer nothing at all
    for host in ["x.view.frames.test", "a.b.view.frames.test"] {
        for path in ["/", "/_/frame.html", "/f/abc"] {
            let r = call(&t.public, "GET", path, &[("host", host)], vec![]).await;
            assert_eq!(r.status, 404, "{host}{path} answered");
        }
    }
    let r = call(&t.public, "POST", "/_/frame.html", &h, vec![]).await;
    assert_eq!(r.status, 404);
    // a service worker's fetch of its script is refused, so no page can install one on the frame address
    let r = call(
        &t.public,
        "GET",
        "/_/frame.html",
        &[("host", "view.frames.test"), ("service-worker", "script")],
        vec![],
    )
    .await;
    assert_eq!(r.status, 404);
}

#[tokio::test]
async fn file_page_loads_html_from_the_frame_address() {
    let t = setup_with(frame_cfg);
    let p = call(&t.public, "GET", "/f/nope", &[], vec![]).await;
    assert!(p
        .text()
        .contains(r#"<meta name="orch-frame" content="https://view.frames.test">"#));
    let csp = p.headers["content-security-policy"].to_str().unwrap();
    assert!(
        csp.contains("frame-src 'self' blob: https://view.frames.test;"),
        "{csp}"
    );
    // without the setting: no frame address, the frame stays on the public URL
    let t = setup();
    let p = call(&t.public, "GET", "/f/nope", &[], vec![]).await;
    assert!(p.text().contains(r#"<meta name="orch-frame" content="">"#));
    assert!(p.headers["content-security-policy"]
        .to_str()
        .unwrap()
        .contains("frame-src 'self' blob:;"));
    // and nothing answers as a frame address
    let r = call(
        &t.public,
        "GET",
        "/_/frame.html",
        &[("host", "view.frames.test")],
        vec![],
    )
    .await;
    assert!(r.headers["content-security-policy"]
        .to_str()
        .unwrap()
        .contains("frame-ancestors 'self'"));
}

/// ORCH-4245: a download can resume; one byte range of the blob comes back as 206, a range past the end as 416.
#[tokio::test]
async fn blob_answers_one_byte_range() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let blob = vector_blob();
    let n = blob.len();
    let r = t.api(&ws, "POST", "/v1/files?days=7", blob.clone()).await;
    let id = r.json()["id"].as_str().unwrap().to_string();
    let url = format!("/f/{id}/blob");
    let get = |range: String| {
        let (t, url) = (&t, url.clone());
        async move { call(&t.public, "GET", &url, &[("range", &range)], vec![]).await }
    };

    let full = call(&t.public, "GET", &url, &[], vec![]).await;
    assert_eq!(full.status, 200);
    assert_eq!(full.headers["accept-ranges"], "bytes");

    let b = get("bytes=0-9".into()).await;
    assert_eq!(b.status, 206);
    assert_eq!(b.body, blob[0..10]);
    assert_eq!(
        b.headers["content-range"],
        format!("bytes 0-9/{n}").as_str()
    );
    assert_eq!(b.headers["content-length"], "10");
    assert_eq!(b.headers["content-type"], "application/octet-stream");
    assert_eq!(b.headers["cache-control"], "no-store");
    assert_eq!(b.headers["access-control-allow-origin"], "*");
    assert!(b.headers.get("x-orch-expires-at").is_some());

    let b = get("bytes=5-".into()).await;
    assert_eq!(b.status, 206);
    assert_eq!(b.body, blob[5..]);
    assert_eq!(
        b.headers["content-range"],
        format!("bytes 5-{}/{n}", n - 1).as_str()
    );

    let b = get("bytes=-4".into()).await;
    assert_eq!(b.status, 206);
    assert_eq!(b.body, blob[n - 4..]);

    let b = get("bytes=10-999999999".into()).await;
    assert_eq!(b.status, 206, "an end past the blob is cut to its end");
    assert_eq!(b.body, blob[10..]);

    let b = get(format!("bytes={n}-")).await;
    assert_eq!(b.status, 416);
    assert!(b.body.is_empty());
    assert_eq!(b.headers["content-range"], format!("bytes */{n}").as_str());

    // several ranges or a broken header: the whole blob, as before
    for whole in ["bytes=0-1,4-5", "bytes=9-2", "pages=1-2"] {
        let b = get(whole.into()).await;
        assert_eq!(b.status, 200, "{whole}");
        assert_eq!(b.body, blob, "{whole}");
    }
    // If-Range can never match (no validators are sent): the whole blob
    let b = call(
        &t.public,
        "GET",
        &url,
        &[("range", "bytes=0-9"), ("if-range", "\"x\"")],
        vec![],
    )
    .await;
    assert_eq!(b.status, 200);
    assert_eq!(b.body, blob);
}

/// ORCH-4802: a database step that fails after the write leaves no file behind, and changes no file.
#[tokio::test]
async fn a_failing_row_leaves_no_file_behind() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let blobs = t.dir.path().join("files");
    let count = || std::fs::read_dir(&blobs).unwrap().count();
    let sql = |q: &str| t.st.db.lock().unwrap().execute_batch(q).unwrap();

    sql("CREATE TRIGGER no_insert BEFORE INSERT ON files BEGIN SELECT RAISE(ABORT, 'no'); END");
    let r = t.api(&ws, "POST", "/v1/files", vector_blob()).await;
    assert_eq!(r.status, 500, "{}", r.text());
    assert_eq!(count(), 0);
    sql("DROP TRIGGER no_insert");

    let id = t.api(&ws, "POST", "/v1/files", vector_blob()).await.json()["id"]
        .as_str()
        .unwrap()
        .to_string();
    let mut other = vector_blob();
    other.extend_from_slice(b"changed");
    sql("CREATE TRIGGER no_update BEFORE UPDATE ON files BEGIN SELECT RAISE(ABORT, 'no'); END");
    let r = t.api(&ws, "PUT", &format!("/v1/files/{id}"), other).await;
    assert_eq!(r.status, 500, "{}", r.text());
    assert_eq!(count(), 1);
    assert_eq!(std::fs::read(blobs.join(&id)).unwrap(), vector_blob());
}

/// ORCH-5032: a restart between writing an upload and storing its row leaves a file only the start sweep finds.
#[tokio::test]
async fn sweep_at_start_removes_old_partial_uploads() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let r = t.api(&ws, "POST", "/v1/files", vector_blob()).await;
    assert_eq!(r.status, 201, "{}", r.text());
    let kept = t.st.cfg.blobs_dir().join(r.json()["id"].as_str().unwrap());
    let dir = t.st.cfg.blobs_dir();
    let gone = [dir.join("f_norow"), dir.join("f_norow.abc.tmp")];
    let other = dir.join("something-else");
    for f in gone.iter().chain([&other]) {
        std::fs::write(f, "1234").unwrap();
    }
    let now = std::time::SystemTime::now();
    assert_eq!(
        orch_publish::sweep::leftovers_at_start(&t.st, now).await,
        (0, 0)
    );
    let later = now + std::time::Duration::from_secs(2 * 3600);
    assert_eq!(
        orch_publish::sweep::leftovers_at_start(&t.st, later).await,
        (2, 8)
    );
    assert!(gone.iter().all(|f| !f.exists()));
    assert!(kept.is_file() && other.is_file());
}
