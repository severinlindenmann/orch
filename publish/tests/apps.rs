mod common;
use common::*;

const STATIC_TOML: &str = "name = \"site\"\nstack = \"static\"\nabout = \"x\"\n";

async fn deploy(t: &T, ws: &(String, String), name: &str, files: &[(&str, &str)], q: &str) -> Resp {
    t.api(ws, "PUT", &format!("/v1/apps/{name}{q}"), bundle(files))
        .await
}

#[tokio::test]
async fn apps_static_private_token_flow() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let r = deploy(
        &t,
        &ws,
        "site",
        &[
            ("app.toml", STATIC_TOML),
            ("index.html", "<h1>hi</h1>"),
            ("notes.md", "# Title\n\n- one\n- **two**\n"),
        ],
        "?days=7",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let j = r.json();
    assert_eq!(j["status"], "running");
    assert_eq!(j["url"], "https://publish.test/a/site");
    let tok = j["view_token"].as_str().unwrap().to_string();
    assert!(tok.starts_with("apv_") && tok.len() == 26);

    // no token: private page 401
    let p = call(&t.public, "GET", "/a/site/", &[], vec![]).await;
    assert_eq!(p.status, 401);
    assert!(p.text().contains("This app is private"));
    // wrong token: 401
    assert_eq!(
        call(&t.public, "GET", "/a/site/?token=apv_nope", &[], vec![])
            .await
            .status,
        401
    );
    // token: cookie + redirect without token
    let r = call(
        &t.public,
        "GET",
        &format!("/a/site/?token={tok}"),
        &[],
        vec![],
    )
    .await;
    assert_eq!(r.status, 302);
    let loc = r.headers["location"].to_str().unwrap().to_string();
    assert!(
        loc.starts_with("/a/site/~") && loc.ends_with('/') && loc.len() == "/a/site/~/".len() + 32
    );
    let cap_base = loc.clone();
    let cookie = r.headers["set-cookie"].to_str().unwrap().to_string();
    assert!(
        cookie.contains("HttpOnly")
            && cookie.contains("SameSite=Lax")
            && cookie.contains("Path=/a/site/")
    );
    let c = cookie.split(';').next().unwrap().to_string();
    // cookie navigation moves to the capability path
    let nav = call(&t.public, "GET", "/a/site/?x=1", &[("cookie", &c)], vec![]).await;
    assert_eq!(nav.status, 302);
    assert_eq!(
        nav.headers["location"].to_str().unwrap(),
        format!("{cap_base}?x=1")
    );
    // a `token` parameter that is not the view link is the app's own: the cookie still counts (ORCH-5616)
    let nav = call(
        &t.public,
        "GET",
        "/a/site/?token=abc",
        &[("cookie", &c)],
        vec![],
    )
    .await;
    assert_eq!(nav.status, 302);
    assert_eq!(
        nav.headers["location"].to_str().unwrap(),
        format!("{cap_base}?token=abc")
    );
    // the capability path serves without any cookie
    let ok = call(&t.public, "GET", &cap_base, &[], vec![]).await;
    assert_eq!(ok.status, 200);
    assert!(ok.text().contains("<h1>hi</h1>"));
    assert_eq!(ok.headers["referrer-policy"], "no-referrer");
    assert_eq!(ok.headers["cache-control"], "private, no-store");
    // no slash after the cap: redirect
    assert_eq!(
        call(
            &t.public,
            "GET",
            cap_base.trim_end_matches('/'),
            &[],
            vec![]
        )
        .await
        .status,
        308
    );
    // wrong cap, no cookie: private page; wrong cap with cookie: not served from the cap
    let bad = format!("/a/site/~{}/", "0".repeat(32));
    let r = call(&t.public, "GET", &bad, &[], vec![]).await;
    assert_eq!(r.status, 401);
    assert!(r.text().contains("This app is private"));
    assert_eq!(
        call(&t.public, "GET", "/a/site/~/", &[], vec![])
            .await
            .status,
        401
    );
    // markdown page rendered
    let md = call(
        &t.public,
        "GET",
        &format!("{cap_base}notes.md"),
        &[],
        vec![],
    )
    .await;
    assert!(md.text().contains("<h1>Title</h1>") && md.text().contains("<strong>two</strong>"));
    // no traversal, app.toml hidden
    assert_eq!(
        call(
            &t.public,
            "GET",
            &format!("{cap_base}app.toml"),
            &[],
            vec![]
        )
        .await
        .status,
        404
    );
    // slash redirect
    assert_eq!(
        call(&t.public, "GET", "/a/site", &[("cookie", &c)], vec![])
            .await
            .status,
        308
    );

    // redeploy keeps token (not returned again); ?new_token=1 makes a new one
    let r2 = deploy(
        &t,
        &ws,
        "site",
        &[("app.toml", STATIC_TOML), ("index.html", "v2")],
        "",
    )
    .await
    .json();
    assert!(r2["view_token"].is_null());
    assert_eq!(
        call(&t.public, "GET", &cap_base, &[], vec![]).await.text(),
        "<title>site</title>v2"
    );
    let r3 = deploy(
        &t,
        &ws,
        "site",
        &[("app.toml", STATIC_TOML), ("index.html", "v3")],
        "?new_token=1",
    )
    .await
    .json();
    assert!(r3["view_token"].as_str().unwrap().starts_with("apv_"));
    assert_eq!(
        call(&t.public, "GET", "/a/site/", &[("cookie", &c)], vec![])
            .await
            .status,
        401
    );
    // a rotated token kills the old capability too
    assert_eq!(
        call(&t.public, "GET", &cap_base, &[], vec![]).await.status,
        401
    );
    // and the new token yields a different cap
    let nt = r3["view_token"].as_str().unwrap();
    let r = call(
        &t.public,
        "GET",
        &format!("/a/site/?token={nt}"),
        &[],
        vec![],
    )
    .await;
    let new_loc = r.headers["location"].to_str().unwrap().to_string();
    assert_ne!(new_loc, cap_base);
    assert_eq!(
        call(&t.public, "GET", &new_loc, &[], vec![]).await.text(),
        "<title>site</title>v3"
    );
}

#[tokio::test]
async fn apps_public_needs_right() {
    let t = setup();
    let basic = t.workspace("A", basic_rights()).await;
    let toml = format!("{STATIC_TOML}public = true\n");
    let r = deploy(
        &t,
        &basic,
        "site",
        &[("app.toml", &toml), ("index.html", "open")],
        "",
    )
    .await;
    assert_eq!(r.status, 403);
    let all = t.workspace("B", all_rights()).await;
    let r = deploy(
        &t,
        &all,
        "site",
        &[("app.toml", &toml), ("index.html", "open")],
        "",
    )
    .await;
    assert_eq!(r.status, 200);
    assert!(r.json()["view_token"].is_null());
    assert_eq!(
        call(&t.public, "GET", "/a/site/", &[], vec![]).await.text(),
        "<title>site</title>open"
    );
}

#[tokio::test]
async fn apps_validation_and_ownership() {
    let t = setup();
    let a = t.workspace("A", basic_rights()).await;
    let b = t.workspace("B", basic_rights()).await;
    assert_eq!(t.api(&a, "PUT", "/v1/apps/X", vec![]).await.status, 422);
    assert_eq!(
        deploy(&t, &a, "site", &[("index.html", "x")], "")
            .await
            .status,
        422
    );
    assert_eq!(
        deploy(
            &t,
            &a,
            "site",
            &[("app.toml", "name = \"other\"\nstack = \"static\"\n")],
            ""
        )
        .await
        .status,
        422
    );
    assert_eq!(
        deploy(
            &t,
            &a,
            "site",
            &[("app.toml", "name = \"site\"\nstack = \"python\"\n")],
            ""
        )
        .await
        .status,
        422
    );
    assert_eq!(
        t.api(&a, "PUT", "/v1/apps/site", b"junk".to_vec())
            .await
            .status,
        422
    );
    assert_eq!(
        deploy(&t, &a, "site", &[("app.toml", STATIC_TOML)], "")
            .await
            .status,
        200
    );
    // name taken by another workspace
    assert_eq!(
        deploy(&t, &b, "site", &[("app.toml", STATIC_TOML)], "")
            .await
            .status,
        409
    );
    assert_eq!(
        t.api(&b, "POST", "/v1/apps/site/stop", vec![]).await.status,
        404
    );
    assert_eq!(
        t.api(&b, "DELETE", "/v1/apps/site", vec![]).await.status,
        404
    );
    assert_eq!(
        t.api(&b, "GET", "/v1/apps", vec![]).await.json()["items"]
            .as_array()
            .unwrap()
            .len(),
        0
    );
    // bundle inside one top folder works
    let r = t
        .api(
            &a,
            "PUT",
            "/v1/apps/boxed",
            bundle(&[
                ("dir/app.toml", "name = \"boxed\"\nstack = \"static\"\n"),
                ("dir/index.html", "boxed"),
            ]),
        )
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
}

#[tokio::test]
async fn apps_python_runs_behind_proxy() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let toml = py_toml("pyapp", "public = true\nstore = \"json\"");
    let r = deploy(
        &t,
        &ws,
        "pyapp",
        &[("app.toml", &toml), ("main.py", PY_APP)],
        "?days=7",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let g = call(&t.public, "GET", "/a/pyapp/some/path?x=1", &[], vec![]).await;
    assert_eq!(g.status, 200);
    assert_eq!(g.text(), "hello /some/path?x=1 /a/pyapp");
    // ORCH-4802: the app gets the path as it was sent: nothing decoded, nothing cut off
    for sent in [
        "my%20file",
        "a%3Fb=1",
        "tag%23one",
        "a%2Fb",
        "caf%C3%A9",
        "50%25",
    ] {
        let g = call(&t.public, "GET", &format!("/a/pyapp/{sent}"), &[], vec![]).await;
        assert_eq!(g.status, 200, "{sent}: {}", g.text());
        assert_eq!(g.text(), format!("hello /{sent} /a/pyapp"));
    }
    let l = t.api(&ws, "GET", "/v1/apps", vec![]).await.json();
    assert_eq!(l["items"][0]["status"], "running");
    assert_eq!(l["items"][0]["stack"], "python");
    assert_eq!(l["items"][0]["store"], "json");
    assert!(t.dir.path().join("apps/pyapp/data").is_dir());

    // stop / restart
    let s = t.api(&ws, "POST", "/v1/apps/pyapp/stop", vec![]).await;
    assert_eq!(s.json()["status"], "stopped");
    let paused = call(&t.public, "GET", "/a/pyapp/", &[], vec![]).await;
    assert_eq!(paused.status, 503);
    assert!(paused.text().contains("This app is paused"));
    let s = t.api(&ws, "POST", "/v1/apps/pyapp/restart", vec![]).await;
    assert_eq!(s.json()["status"], "running");
    assert_eq!(
        call(&t.public, "GET", "/a/pyapp/x", &[], vec![])
            .await
            .text(),
        "hello /x /a/pyapp"
    );

    // delete removes code and data
    assert_eq!(
        t.api(&ws, "DELETE", "/v1/apps/pyapp", vec![]).await.status,
        204
    );
    assert_eq!(
        call(&t.public, "GET", "/a/pyapp/", &[], vec![])
            .await
            .status,
        404
    );
    assert!(!t.dir.path().join("apps/pyapp").exists());
}

#[tokio::test]
async fn apps_failed_test_keeps_old_version() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let ok = py_toml("keep", "public = true");
    assert_eq!(
        deploy(
            &t,
            &ws,
            "keep",
            &[("app.toml", &ok), ("main.py", PY_APP)],
            ""
        )
        .await
        .status,
        200
    );
    let bad = py_toml("keep", "public = true\ntest = \"echo boom-output; exit 1\"");
    let r = deploy(
        &t,
        &ws,
        "keep",
        &[("app.toml", &bad), ("main.py", "raise SystemExit(0)")],
        "",
    )
    .await;
    assert_eq!(r.status, 422);
    let j = r.json();
    assert_eq!(j["error"], "test_failed");
    assert!(j["output"].as_str().unwrap().contains("boom-output"));
    // old version still answers
    assert_eq!(
        call(&t.public, "GET", "/a/keep/", &[], vec![]).await.text(),
        "hello / /a/keep"
    );
}

#[tokio::test]
async fn apps_failed_health_keeps_old_version() {
    let t = setup_with(|c| c.health_secs = 3);
    let ws = t.workspace("A", all_rights()).await;
    let ok = py_toml("hk", "public = true");
    assert_eq!(
        deploy(&t, &ws, "hk", &[("app.toml", &ok), ("main.py", PY_APP)], "")
            .await
            .status,
        200
    );
    let r = deploy(
        &t,
        &ws,
        "hk",
        &[
            ("app.toml", &ok),
            ("main.py", "import sys\nprint('crash-output')\nsys.exit(3)"),
        ],
        "",
    )
    .await;
    assert_eq!(r.status, 422);
    assert_eq!(r.json()["error"], "health_failed");
    let (msg, out) = (r.json()["message"].clone(), r.json()["output"].clone());
    let (msg, out) = (msg.as_str().unwrap(), out.as_str().unwrap());
    assert!(out.contains("crash-output"));
    // it ended by itself: the refusal says so, with its exit code
    assert!(
        msg.contains("stopped by itself before it answered"),
        "{msg}"
    );
    assert!(msg.ends_with("The old version is still running."), "{msg}");
    assert!(out.contains("(exit code 3)"), "{out}");
    assert_eq!(
        call(&t.public, "GET", "/a/hk/", &[], vec![]).await.text(),
        "hello / /a/hk"
    );
    // a first deploy that ends at once and prints nothing: no old version is claimed
    let new = py_toml("hq", "public = true");
    let r = deploy(
        &t,
        &ws,
        "hq",
        &[("app.toml", &new), ("main.py", "import sys\nsys.exit(0)")],
        "",
    )
    .await;
    assert_eq!(r.status, 422);
    let (msg, out) = (r.json()["message"].clone(), r.json()["output"].clone());
    let (msg, out) = (msg.as_str().unwrap(), out.as_str().unwrap());
    assert!(!msg.contains("old version"), "{msg}");
    assert!(
        out.contains("(exit code 0). It wrote nothing to its log."),
        "{out}"
    );
}

#[tokio::test]
async fn apps_sweep_removes_expired() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    deploy(&t, &ws, "site", &[("app.toml", STATIC_TOML)], "").await;
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE apps SET expires_at='2000-01-01T00:00:00Z'", [])
        .unwrap();
    let c = "orch_app_site=x";
    assert_eq!(
        call(&t.public, "GET", "/a/site/", &[("cookie", c)], vec![])
            .await
            .status,
        410
    );
    orch_publish::sweep::sweep(&t.st).await;
    assert_eq!(
        call(&t.public, "GET", "/a/site/", &[], vec![]).await.status,
        404
    );
    assert!(!t.dir.path().join("apps/site").exists());
}

/// ORCH-3786: the sweep reads an app again under the lock; an app its owner extended while the sweep
/// waited stays, an app whose deploy runs is left for the next sweep.
#[tokio::test]
async fn apps_sweep_keeps_an_app_extended_while_it_waited() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    for n in ["olda", "oldb", "oldc"] {
        let toml = format!("name = \"{n}\"\nstack = \"static\"\n");
        let r = deploy(&t, &ws, n, &[("app.toml", &toml), ("index.html", "x")], "").await;
        assert_eq!(r.status, 200, "{}", r.text());
    }
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE apps SET expires_at='2000-01-01T00:00:00Z'", [])
        .unwrap();
    // the sweep goes through the apps in this order: the first is swept, the last is extended while it waits
    let order: Vec<String> = orch_publish::db::all_apps(&t.st.db.lock().unwrap())
        .unwrap()
        .into_iter()
        .map(|a| a.name)
        .filter(|n| n != "oldc")
        .collect();
    let (swept, extended) = (order[0].clone(), order[1].clone());
    // a deploy of oldc holds its name
    let nl = orch_publish::apps::name_lock(&t.st, "oldc");
    let deploying = nl.lock().await;
    let held = t.st.app_lock.lock().await;
    let st = t.st.clone();
    let sweep = tokio::spawn(async move { orch_publish::sweep::sweep(&st).await });
    tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    // the owner extends one while the sweep waits for the lock (queued before the sweep's turn for it)
    let (router, auth, id) = (t.public.clone(), format!("Bearer {}", ws.1), ws.0.clone());
    let uri = format!("/v1/apps/{extended}?days=30");
    let patch = tokio::spawn(async move {
        call(
            &router,
            "PATCH",
            &uri,
            &[("x-orch-workspace", &id), ("authorization", &auth)],
            vec![],
        )
        .await
    });
    tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    drop(held);
    let r = patch.await.unwrap();
    assert_eq!(r.status, 200, "{}", r.text());
    sweep.await.unwrap();
    drop(deploying);
    let c = t.st.db.lock().unwrap();
    assert!(orch_publish::db::get_app(&c, &swept).unwrap().is_none());
    assert!(
        orch_publish::db::get_app(&c, &extended).unwrap().is_some(),
        "extended app was swept"
    );
    assert!(
        orch_publish::db::get_app(&c, "oldc").unwrap().is_some(),
        "app under deploy was swept"
    );
    drop(c);
    assert!(t.dir.path().join(format!("apps/{extended}")).exists());
}

/// ORCH-3794: a workspace deleted while its deploy runs gets no app row (the deploy refuses at its switch),
/// and an upload that authenticated before the delete stores no file.
#[tokio::test]
async fn apps_workspace_delete_during_deploy_and_upload_leaves_nothing() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let toml = py_toml("slowd", "public = true");
    let src = "import os, time\ntime.sleep(1.5)\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\nclass H(BaseHTTPRequestHandler):\n    def do_GET(self):\n        self.send_response(200)\n        self.send_header('Content-Length', '2')\n        self.end_headers()\n        self.wfile.write(b'ok')\nHTTPServer(('127.0.0.1', int(os.environ['PORT'])), H).serve_forever()\n";
    let (router, auth, id) = (t.public.clone(), format!("Bearer {}", ws.1), ws.0.clone());
    let body = bundle(&[("app.toml", &toml), ("main.py", src)]);
    let dep = tokio::spawn(async move {
        call(
            &router,
            "PUT",
            "/v1/apps/slowd",
            &[("x-orch-workspace", &id), ("authorization", &auth)],
            body,
        )
        .await
    });
    tokio::time::sleep(std::time::Duration::from_millis(500)).await;
    // the upload authenticated before the delete (its workspace struct is from then)
    let w = orch_publish::db::get_workspace(&t.st.db.lock().unwrap(), &ws.0)
        .unwrap()
        .unwrap();
    let r = t
        .adm(
            "DELETE",
            &format!("/admin/api/workspaces/{}", ws.0),
            serde_json::Value::Null,
        )
        .await;
    assert_eq!(r.status, 204, "{}", r.text());
    let up = orch_publish::files::upload(&t.st, &w, incoming(&t.st), None, None);
    assert!(up.is_err(), "upload for a deleted workspace was stored");
    let r = dep.await.unwrap();
    assert_ne!(r.status, 200, "{}", r.text());
    let c = t.st.db.lock().unwrap();
    assert!(orch_publish::db::get_app(&c, "slowd").unwrap().is_none());
    assert!(orch_publish::db::file_ids_of(&c, &ws.0).unwrap().is_empty());
    drop(c);
    // no code version left (the started process may leave its home under data/, as any failed first deploy)
    let versions: Vec<_> = std::fs::read_dir(t.dir.path().join("apps/slowd"))
        .map(|rd| {
            rd.flatten()
                .filter(|e| e.file_name().to_string_lossy().starts_with('v'))
                .map(|e| e.path())
                .collect()
        })
        .unwrap_or_default();
    assert!(versions.is_empty(), "app code left: {versions:?}");
    let left: Vec<_> = std::fs::read_dir(t.dir.path().join("files"))
        .unwrap()
        .collect();
    assert!(left.is_empty(), "blob left behind: {left:?}");
}

/// ORCH-4010: a workspace with a static app and a file; returns (workspace, file id).
async fn ws_with_app_and_file(t: &T) -> ((String, String), String) {
    let ws = t.workspace("A", all_rights()).await;
    let r = deploy(
        t,
        &ws,
        "gone",
        &[
            ("app.toml", &STATIC_TOML.replace("site", "gone")),
            ("index.html", "hi"),
        ],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let w = orch_publish::db::get_workspace(&t.st.db.lock().unwrap(), &ws.0)
        .unwrap()
        .unwrap();
    let f = orch_publish::files::upload(&t.st, &w, incoming(&t.st), None, None).unwrap();
    (ws, f["id"].as_str().unwrap().to_string())
}

fn left_of(t: &T, ws: &str) -> (bool, usize) {
    let c = t.st.db.lock().unwrap();
    (
        orch_publish::db::get_app(&c, "gone").unwrap().is_some(),
        orch_publish::db::file_ids_of(&c, ws).unwrap().len(),
    )
}

/// ORCH-4010: a delete cut off after the workspace row went (restart, error) can be finished with a second
/// DELETE instead of a 404, and the files of the gone workspace are not served meanwhile.
#[tokio::test]
async fn apps_cut_off_workspace_delete_can_be_finished() {
    let t = setup();
    let (ws, fid) = ws_with_app_and_file(&t).await;
    // what is left after a delete stopped right after its first step
    orch_publish::db::delete_workspace(&t.st.db.lock().unwrap(), &ws.0).unwrap();
    assert_eq!(left_of(&t, &ws.0), (true, 1));
    for path in [format!("/f/{fid}"), format!("/f/{fid}/blob")] {
        let r = call(&t.public, "GET", &path, &[], vec![]).await;
        assert_eq!(r.status, 404, "{path} still served");
    }
    let uri = format!("/admin/api/workspaces/{}", ws.0);
    // the preview the CLI asks for first still answers, with what is left
    let r = t
        .adm("GET", &format!("{uri}/removal"), serde_json::Value::Null)
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(
        r.json()["removes"],
        serde_json::json!({"files": 1, "apps": 1})
    );
    let r = t.adm("DELETE", &uri, serde_json::Value::Null).await;
    assert_eq!(r.status, 204, "{}", r.text());
    assert_eq!(left_of(&t, &ws.0), (false, 0));
    assert!(std::fs::read_dir(t.dir.path().join("files"))
        .unwrap()
        .next()
        .is_none());
    // nothing left: now it is an unknown workspace
    let r = t.adm("DELETE", &uri, serde_json::Value::Null).await;
    assert_eq!(r.status, 404, "{}", r.text());
    let r = t
        .adm("GET", &format!("{uri}/removal"), serde_json::Value::Null)
        .await;
    assert_eq!(r.status, 404, "{}", r.text());
}

/// ORCH-4010: the hourly sweep finishes a cut-off delete on its own.
#[tokio::test]
async fn apps_sweep_removes_what_a_deleted_workspace_left() {
    let t = setup();
    let (ws, _) = ws_with_app_and_file(&t).await;
    let other = t.workspace("B", all_rights()).await;
    let r = deploy(
        &t,
        &other,
        "site",
        &[("app.toml", STATIC_TOML), ("index.html", "x")],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    orch_publish::db::delete_workspace(&t.st.db.lock().unwrap(), &ws.0).unwrap();
    orch_publish::sweep::sweep(&t.st).await;
    assert_eq!(left_of(&t, &ws.0), (false, 0));
    let c = t.st.db.lock().unwrap();
    assert!(
        orch_publish::db::get_app(&c, "site").unwrap().is_some(),
        "other workspace kept"
    );
    assert!(orch_publish::db::orphan_workspaces(&c).unwrap().is_empty());
}

/// ORCH-4010: an admin client that gives up while the delete waits for a running deploy does not stop it.
#[tokio::test]
async fn apps_workspace_delete_finishes_when_the_client_gives_up() {
    let t = setup();
    let (ws, _) = ws_with_app_and_file(&t).await;
    // a deploy of the app is running (it holds the name lock)
    let nl = orch_publish::apps::name_lock(&t.st, "gone");
    let held = nl.lock().await;
    let uri = format!("/admin/api/workspaces/{}", ws.0);
    let cut = tokio::time::timeout(
        std::time::Duration::from_millis(300),
        t.adm("DELETE", &uri, serde_json::Value::Null),
    )
    .await;
    assert!(cut.is_err(), "the delete should still wait for the deploy");
    drop(held);
    for _ in 0..100 {
        if left_of(&t, &ws.0) == (false, 0) {
            return;
        }
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
    }
    panic!("the delete stopped halfway: {:?}", left_of(&t, &ws.0));
}

/// A small encrypted file that came in whole.
fn incoming(st: &orch_publish::State) -> orch_publish::files::Incoming {
    let part = orch_publish::files::PartFile::new(st);
    std::fs::write(part.path(), vector_blob()).unwrap();
    orch_publish::files::Incoming::new(part, vector_blob().len() as u64).unwrap()
}

const ECHO_APP: &str = r#"import os, json
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({k.lower(): v for k, v in self.headers.items()}).encode()
        self.send_response(200)
        self.send_header("Service-Worker-Allowed", "/")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
"#;

#[tokio::test]
async fn apps_proxy_strips_orch_credentials() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let toml = py_toml("echo", "public = true");
    assert_eq!(
        deploy(
            &t,
            &ws,
            "echo",
            &[("app.toml", &toml), ("main.py", ECHO_APP)],
            ""
        )
        .await
        .status,
        200
    );
    let r = call(
        &t.public,
        "GET",
        "/a/echo/",
        &[
            ("authorization", "Bearer orp_secret"),
            ("x-orch-workspace", "ws_x"),
            ("x-orch-admin", "adm"),
            ("cookie", "orch_admin=a; orch_app_other=tok; mine=1"),
        ],
        vec![],
    )
    .await;
    assert_eq!(r.status, 200);
    assert!(r.headers.get("service-worker-allowed").is_none());
    let h = r.json();
    assert!(
        h.get("authorization").is_none()
            && h.get("x-orch-workspace").is_none()
            && h.get("x-orch-admin").is_none()
    );
    assert_eq!(h["cookie"], "mine=1");
    // the app's own key in Authorization reaches it (a phone app that sends only this header);
    // this server's own keys never do, in whatever scheme they come
    for (sent, passed) in [
        ("Bearer gps_k3y", true),
        ("bearer gps_k3y", true),
        ("Basic dXNlcjpwdw==", false),
        ("Digest username=\"u\"", false),
        ("Bearer x.APV_view", false),
        ("Bearer \"orp_x\"", false),
        ("Bearer apv_view", false),
        ("Token orp_secret", false),
        ("orp_secret", false),
    ] {
        let r = call(
            &t.public,
            "GET",
            "/a/echo/",
            &[("authorization", sent)],
            vec![],
        )
        .await;
        assert_eq!(r.status, 200, "{sent}");
        let h = r.json();
        if passed {
            assert_eq!(h["authorization"], sent);
        } else {
            assert!(h.get("authorization").is_none(), "{sent} reached the app");
        }
    }
}

#[tokio::test]
async fn static_html_gets_default_title_and_lang_only_when_missing() {
    let t = setup();
    let toml = format!("{STATIC_TOML}public = true\n");
    let ws = t.workspace("A", all_rights()).await;
    let r = deploy(
        &t,
        &ws,
        "site",
        &[
            ("app.toml", &toml),
            (
                "index.html",
                "<!doctype html><html><head></head><body>a</body></html>",
            ),
            (
                "full.html",
                "<html lang=\"de\"><head><title>Mine</title></head></html>",
            ),
        ],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let a = call(&t.public, "GET", "/a/site/", &[], vec![]).await;
    let (st, body) = (a.status, a.text());
    if st == 200 {
        assert!(
            body.contains("<html lang=\"en\"><head><title>site</title>"),
            "{body}"
        );
        let b = call(&t.public, "GET", "/a/site/full.html", &[], vec![]).await;
        assert_eq!(
            b.text(),
            "<html lang=\"de\"><head><title>Mine</title></head></html>"
        );
    } else {
        panic!("status {st}: {body}");
    }
}

#[tokio::test]
async fn apps_delete_with_a_dotdot_name_touches_nothing() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let marker = t.st.cfg.apps_dir.join("marker");
    std::fs::create_dir_all(&marker).unwrap();
    for n in ["%2e%2e", "..", "a%2Fb"] {
        let r = t.api(&ws, "DELETE", &format!("/v1/apps/{n}"), vec![]).await;
        assert!(
            r.status.as_u16() == 404 || r.status.as_u16() == 400,
            "{n}: {}",
            r.status
        );
    }
    assert!(marker.is_dir());
}

// ---- #614: apps are sandboxed from each other

fn csp_all(r: &Resp) -> Vec<String> {
    r.headers
        .get_all("content-security-policy")
        .iter()
        .map(|v| v.to_str().unwrap().to_string())
        .collect()
}

fn assert_sandboxed(r: &Resp, what: &str) {
    let all = csp_all(r);
    let ours = all
        .iter()
        .find(|c| c.starts_with("sandbox allow-scripts allow-forms"))
        .unwrap_or_else(|| panic!("{what}: no sandbox CSP in {all:?}"));
    assert_eq!(
        ours,
        "sandbox allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox allow-modals allow-downloads",
        "{what}"
    );
    for c in &all {
        assert!(!c.contains("allow-same-origin"), "{what}");
        assert!(!c.contains("allow-top-navigation"), "{what}");
    }
}

const CSP_APP: &str = r#"import os, json
from http.server import BaseHTTPRequestHandler, HTTPServer
HITS = []
class H(BaseHTTPRequestHandler):
    def _reply(self, extra=None):
        HITS.append(self.command)
        body = json.dumps(HITS).encode()
        self.send_response(200)
        self.send_header("Content-Security-Policy", "default-src 'self'")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self): self._reply()
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self._reply()
    def do_OPTIONS(self): self._reply()
    def log_message(self, *a):
        pass
HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
"#;

#[tokio::test]
async fn apps_static_responses_are_sandboxed() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let r = deploy(
        &t,
        &ws,
        "site",
        &[
            ("app.toml", STATIC_TOML),
            ("index.html", "<h1>hi</h1>"),
            ("a.css", "body{}"),
            ("notes.md", "# T\n"),
        ],
        "?days=7",
    )
    .await;
    let tok = r.json()["view_token"].as_str().unwrap().to_string();
    // private notice (no cookie), wrong-token notice
    assert_sandboxed(
        &call(&t.public, "GET", "/a/site/", &[], vec![]).await,
        "private notice",
    );
    // missing app
    assert_sandboxed(
        &call(&t.public, "GET", "/a/nope/", &[], vec![]).await,
        "unknown app",
    );
    // token redirect
    let red = call(
        &t.public,
        "GET",
        &format!("/a/site/?token={tok}"),
        &[],
        vec![],
    )
    .await;
    assert_sandboxed(&red, "token redirect");
    let c = red.headers["set-cookie"]
        .to_str()
        .unwrap()
        .split(';')
        .next()
        .unwrap()
        .to_string();
    let cap = red.headers["location"].to_str().unwrap().to_string();
    for (path, what) in [
        (cap.clone(), "html"),
        (format!("{cap}a.css"), "css"),
        (format!("{cap}notes.md"), "md"),
    ] {
        let r = call(&t.public, "GET", &path, &[], vec![]).await;
        assert_eq!(r.status, 200, "{what}");
        assert_eq!(r.headers["referrer-policy"], "no-referrer", "{what}");
        assert_sandboxed(&r, what);
        // private app: a null origin gets CORS only because the path carries the capability
        let r = call(&t.public, "GET", &path, &[("origin", "null")], vec![]).await;
        assert_eq!(r.headers["access-control-allow-origin"], "null", "{what}");
        assert!(r.headers.get("access-control-allow-credentials").is_none());
        // the same request without the capability (cookie path) gets none
        let r = call(
            &t.public,
            "GET",
            &path.replacen(&cap, "/a/site/", 1),
            &[("origin", "null"), ("cookie", &c)],
            vec![],
        )
        .await;
        assert!(
            r.headers.get("access-control-allow-origin").is_none(),
            "{what}"
        );
    }
    // preflight on the capability path is answered, without it is not
    let pf = call(
        &t.public,
        "OPTIONS",
        &cap,
        &[
            ("origin", "null"),
            ("access-control-request-method", "POST"),
        ],
        vec![],
    )
    .await;
    assert_eq!(pf.status, 204);
    assert_eq!(pf.headers["access-control-allow-origin"], "null");
    // no private-network request, no private-network allow
    assert!(pf
        .headers
        .get("access-control-allow-private-network")
        .is_none());
    // Chrome's private-network check asks for it on the capability path and gets it (ORCH-3325)
    let pf = call(
        &t.public,
        "OPTIONS",
        &format!("{cap}api/photos"),
        &[
            ("origin", "null"),
            ("access-control-request-method", "GET"),
            ("access-control-request-private-network", "true"),
        ],
        vec![],
    )
    .await;
    assert_eq!(pf.status, 204);
    assert_eq!(pf.headers["access-control-allow-origin"], "null");
    assert_eq!(pf.headers["access-control-allow-private-network"], "true");
    // without the capability: neither CORS nor the private-network allow
    let pf = call(
        &t.public,
        "OPTIONS",
        "/a/site/api/photos",
        &[
            ("origin", "null"),
            ("access-control-request-method", "GET"),
            ("access-control-request-private-network", "true"),
        ],
        vec![],
    )
    .await;
    assert!(pf.headers.get("access-control-allow-origin").is_none());
    assert!(pf
        .headers
        .get("access-control-allow-private-network")
        .is_none());
    let pf = call(
        &t.public,
        "OPTIONS",
        "/a/site/",
        &[
            ("origin", "null"),
            ("access-control-request-method", "POST"),
        ],
        vec![],
    )
    .await;
    assert!(pf.headers.get("access-control-allow-origin").is_none());
    assert_sandboxed(&pf, "private preflight");
    // paused
    t.api(&ws, "POST", "/v1/apps/site/stop", vec![]).await;
    let r = call(&t.public, "GET", &cap, &[], vec![]).await;
    assert_eq!(r.status, 503);
    assert_sandboxed(&r, "paused notice");
    // expired
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE apps SET expires_at='2000-01-01T00:00:00Z'", [])
        .unwrap();
    let r = call(&t.public, "GET", "/a/site/", &[("cookie", &c)], vec![]).await;
    assert_eq!(r.status, 410);
    assert_sandboxed(&r, "expired notice");
}

#[tokio::test]
async fn apps_public_proxy_sandbox_and_cors_for_null_origin() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let toml = py_toml("poll", "public = true");
    assert_eq!(
        deploy(
            &t,
            &ws,
            "poll",
            &[("app.toml", &toml), ("main.py", CSP_APP)],
            ""
        )
        .await
        .status,
        200
    );
    // backend sends its own CSP: ours is added next to it, never replaced
    let r = call(&t.public, "GET", "/a/poll/", &[], vec![]).await;
    assert_eq!(r.status, 200);
    assert!(csp_all(&r).iter().any(|c| c == "default-src 'self'"));
    assert_sandboxed(&r, "proxied");
    // null origin gets ACAO null (overriding the backend's wildcard), no credentials
    let r = call(
        &t.public,
        "POST",
        "/a/poll/vote",
        &[("origin", "null")],
        b"{}".to_vec(),
    )
    .await;
    assert_eq!(r.headers["access-control-allow-origin"], "null");
    assert!(r.headers.get("access-control-allow-credentials").is_none());
    assert_sandboxed(&r, "proxied post");
    // preflight: answered here, backend never sees OPTIONS
    let pf = call(
        &t.public,
        "OPTIONS",
        "/a/poll/vote",
        &[
            ("origin", "null"),
            ("access-control-request-method", "POST"),
            (
                "access-control-request-headers",
                "content-type, authorization",
            ),
        ],
        vec![],
    )
    .await;
    assert_eq!(pf.status, 204);
    assert_eq!(pf.headers["access-control-allow-origin"], "null");
    assert_eq!(
        pf.headers["access-control-allow-methods"],
        "GET, POST, PUT, PATCH, DELETE"
    );
    assert_eq!(
        pf.headers["access-control-allow-headers"],
        "content-type, accept, x-requested-with, authorization"
    );
    assert_eq!(pf.headers["access-control-max-age"], "600");
    assert!(pf
        .headers
        .get("access-control-allow-private-network")
        .is_none());
    assert_sandboxed(&pf, "preflight");
    // a public app asked through Chrome's private-network check gets the allow too (ORCH-3325)
    let pf = call(
        &t.public,
        "OPTIONS",
        "/a/poll/vote",
        &[
            ("origin", "null"),
            ("access-control-request-method", "POST"),
            ("access-control-request-private-network", "true"),
        ],
        vec![],
    )
    .await;
    assert_eq!(pf.status, 204);
    assert_eq!(pf.headers["access-control-allow-private-network"], "true");
    let hits = call(&t.public, "GET", "/a/poll/", &[], vec![]).await.json();
    assert!(!hits.to_string().contains("OPTIONS"), "{hits}");
}

#[tokio::test]
async fn apps_public_static_null_origin_gets_cors() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let toml = format!("{STATIC_TOML}public = true\n");
    deploy(
        &t,
        &ws,
        "site",
        &[("app.toml", &toml), ("index.html", "x")],
        "",
    )
    .await;
    let r = call(&t.public, "GET", "/a/site/", &[("origin", "null")], vec![]).await;
    assert_eq!(r.headers["access-control-allow-origin"], "null");
    // other origins get nothing
    let r = call(
        &t.public,
        "GET",
        "/a/site/",
        &[("origin", "https://evil.test")],
        vec![],
    )
    .await;
    assert!(r.headers.get("access-control-allow-origin").is_none());
}

const PATH_APP: &str = r#"import os
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = self.path.encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
"#;

#[tokio::test]
async fn apps_private_proxy_strips_the_cap_before_forwarding() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let toml = py_toml("priv", "");
    let r = deploy(
        &t,
        &ws,
        "priv",
        &[("app.toml", &toml), ("main.py", PATH_APP)],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let tok = r.json()["view_token"].as_str().unwrap().to_string();
    let red = call(
        &t.public,
        "GET",
        &format!("/a/priv/some/x?token={tok}&a=1"),
        &[],
        vec![],
    )
    .await;
    assert_eq!(red.status, 302);
    let loc = red.headers["location"].to_str().unwrap().to_string();
    assert!(loc.contains("/~") && loc.ends_with("/some/x?a=1"), "{loc}");
    let g = call(&t.public, "GET", &loc, &[], vec![]).await;
    assert_eq!(g.status, 200);
    assert_eq!(g.text(), "/some/x?a=1");
    assert_eq!(g.headers["referrer-policy"], "no-referrer");
    assert!(g.headers.get("access-control-allow-origin").is_none());
    let gn = call(&t.public, "GET", &loc, &[("origin", "null")], vec![]).await;
    assert_eq!(gn.headers["access-control-allow-origin"], "null");
    // wrong cap: private page, nothing forwarded
    let bad = call(
        &t.public,
        "GET",
        &format!("/a/priv/~{}/x", "1".repeat(32)),
        &[],
        vec![],
    )
    .await;
    assert_eq!(bad.status, 401);
}

/// ORCH-4214: a shared page in the frame address (`publish-view.<domain>`) is the same site as the public
/// address, so the browser sends the private app's SameSite=Lax cookie with its writes. A write with the
/// cookie is let through only from the public address itself (or from a client that names no origin).
#[tokio::test]
async fn apps_private_cookie_writes_only_from_the_public_address() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let toml = py_toml("priv", "");
    let r = deploy(
        &t,
        &ws,
        "priv",
        &[("app.toml", &toml), ("main.py", PATH_APP)],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let tok = r.json()["view_token"].as_str().unwrap().to_string();
    let red = call(
        &t.public,
        "GET",
        &format!("/a/priv/?token={tok}"),
        &[],
        vec![],
    )
    .await;
    assert_eq!(red.status, 302);
    let set = red.headers["set-cookie"].to_str().unwrap().to_string();
    let c = set.split(';').next().unwrap().to_string();
    let frame = [
        ("cookie", c.as_str()),
        ("origin", "https://publish-view.test"),
        ("sec-fetch-site", "same-site"),
    ];
    for m in ["POST", "PUT", "DELETE", "PATCH"] {
        let r = call(&t.public, m, "/a/priv/x", &frame, b"a=1".to_vec()).await;
        assert_eq!(r.status, 403, "{m}");
    }
    for (hdr, val, ok) in [
        ("origin", "https://publish-view.test", false),
        ("origin", "null", false),
        ("sec-fetch-site", "same-site", false),
        ("sec-fetch-site", "cross-site", false),
        ("origin", "https://publish.test", true),
        ("sec-fetch-site", "same-origin", true),
    ] {
        let r = call(
            &t.public,
            "POST",
            "/a/priv/x",
            &[("cookie", &c), (hdr, val)],
            vec![],
        )
        .await;
        assert_eq!(r.status == 403, !ok, "{hdr}: {val}");
    }
    // a cookie of the same name tossed in before the real one (a longer path sorts first) does not lock out
    let tossed = format!("orch_app_priv=junk; {c}");
    let g = call(
        &t.public,
        "GET",
        "/a/priv/x",
        &[("cookie", &tossed)],
        vec![],
    )
    .await;
    assert_eq!(g.status, 302);
    // reading is unchanged: a GET with the cookie still moves to the app's secret address
    let g = call(&t.public, "GET", "/a/priv/x", &frame, vec![]).await;
    assert_eq!(g.status, 302);
    // without a cookie it stays the plain private page
    let n = call(
        &t.public,
        "POST",
        "/a/priv/x",
        &[("origin", "https://publish.test")],
        vec![],
    )
    .await;
    assert_eq!(n.status, 401);
}

const COOKIE_ECHO_APP: &str = r#"import os
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def answer(self):
        body = ("cookie=" + (self.headers.get("Cookie") or "")).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    do_GET = do_POST = do_PUT = do_DELETE = answer
    def log_message(self, *a):
        pass
HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
"#;

/// ORCH-4214: with a frame address set, a write reaches an app on the public address with its cookies only
/// from that address itself (or from a client without browser headers). From the frame, a page in it that hides
/// its origin (no-referrer, or a redirect through another site) or a sibling site, the cookies are taken off: the
/// app sees a signed-out write (not a refusal, so a cookie tossed onto the domain cannot block apps).
#[tokio::test]
async fn apps_take_cookies_off_writes_from_the_frame_address() {
    let t = setup_with(|c| c.frame_url = Some("https://publish-view.test".into()));
    let ws = t.workspace("A", all_rights()).await;
    let toml = py_toml("echo", "public = true");
    let r = deploy(
        &t,
        &ws,
        "echo",
        &[("app.toml", &toml), ("main.py", COOKIE_ECHO_APP)],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let frame = "https://publish-view.test";
    let ck = ("cookie", "session=1");
    for hdrs in [
        vec![ck, ("origin", frame), ("sec-fetch-site", "same-site")],
        vec![ck, ("origin", "null"), ("sec-fetch-site", "same-site")],
        vec![ck, ("origin", "null"), ("sec-fetch-site", "cross-site")],
        vec![ck, ("origin", "null")],
        vec![
            ck,
            ("origin", "https://www.test"),
            ("sec-fetch-site", "same-site"),
        ],
        vec![
            ck,
            ("origin", "https://publish.test"),
            ("sec-fetch-site", "same-site"),
        ],
        vec![ck, ("sec-fetch-site", "cross-site")],
    ] {
        for m in ["POST", "PUT", "DELETE"] {
            let r = call(&t.public, m, "/a/echo/x", &hdrs, vec![]).await;
            assert_eq!(
                (r.status.as_u16(), r.text()),
                (200, "cookie=".into()),
                "{m} {hdrs:?}"
            );
        }
    }
    // the cookies stay on reads, from the public address itself and for a client without browser headers
    for (m, hdrs) in [
        (
            "GET",
            vec![ck, ("origin", frame), ("sec-fetch-site", "same-site")],
        ),
        ("POST", vec![ck]),
        (
            "POST",
            vec![
                ck,
                ("origin", "https://publish.test"),
                ("sec-fetch-site", "same-origin"),
            ],
        ),
    ] {
        let r = call(&t.public, m, "/a/echo/x", &hdrs, vec![]).await;
        assert_eq!(r.status, 200, "{m} {hdrs:?}");
        assert_eq!(r.text(), "cookie=session=1", "{m} {hdrs:?}");
    }
}

/// ORCH-4214: with a frame address set, a private app's cookie on a write from the frame is taken off, so the
/// write is signed out (401) and never reaches the app.
#[tokio::test]
async fn apps_private_cookie_write_from_the_frame_is_signed_out() {
    let t = setup_with(|c| c.frame_url = Some("https://publish-view.test".into()));
    let ws = t.workspace("A", all_rights()).await;
    let toml = py_toml("priv", "");
    let r = deploy(
        &t,
        &ws,
        "priv",
        &[("app.toml", &toml), ("main.py", COOKIE_ECHO_APP)],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let tok = r.json()["view_token"].as_str().unwrap().to_string();
    let red = call(
        &t.public,
        "GET",
        &format!("/a/priv/?token={tok}"),
        &[],
        vec![],
    )
    .await;
    let set = red.headers["set-cookie"].to_str().unwrap().to_string();
    let c = set.split(';').next().unwrap().to_string();
    let hdrs = [
        ("cookie", c.as_str()),
        ("origin", "https://publish-view.test"),
        ("sec-fetch-site", "same-site"),
    ];
    let r = call(&t.public, "POST", "/a/priv/x", &hdrs, vec![]).await;
    assert_eq!(r.status, 401);
    assert!(!r.text().contains("cookie="));
}

/// ORCH-4214: without a frame address nothing changes for public apps (an app's own cookies on writes from
/// its sandboxed page, Origin null, still reach it).
#[tokio::test]
async fn apps_without_a_frame_address_keep_cookie_writes() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let toml = py_toml("echo", "public = true");
    let r = deploy(
        &t,
        &ws,
        "echo",
        &[("app.toml", &toml), ("main.py", COOKIE_ECHO_APP)],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let hdrs = [
        ("cookie", "session=1"),
        ("origin", "null"),
        ("sec-fetch-site", "cross-site"),
    ];
    let r = call(&t.public, "POST", "/a/echo/x", &hdrs, vec![]).await;
    assert_eq!(r.text(), "cookie=session=1");
}

const COOKIE_APP: &str = r#"import os
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        for c in ["orch_app_other=1; Path=/a/ck/", "ORCH_admin=x; Path=/a/ck/", "o=1; Path=/a/other/", "d=1; Path=/a/ck/; Domain=x.test",
                  "nopath=1", "__Host-h=1; Path=/a/ck/", "__SECURE-s=1; Path=/a/ck/", "mine=1; Path=/a/ck/", "mine2=1; path=/a/ck/sub; HttpOnly", "dot=1; Path=/a/ck/../other/"]:
            self.send_header("Set-Cookie", c)
        self.send_header("Clear-Site-Data", '"cookies"')
        for h, v in [("NEL", '{"report_to":"x","max_age":9}'), ("Report-To", '{"group":"x"}'), ("Reporting-Endpoints", 'x="https://evil.test/"'),
                     ("Strict-Transport-Security", "max-age=9"), ("Alt-Svc", 'h3=":443"'), ("Accept-CH", "Sec-CH-UA"),
                     ("Critical-CH", "Sec-CH-UA"), ("Origin-Agent-Cluster", "?1")]:
            self.send_header(h, v)
        self.send_header("Refresh", "0; url=http://evil.test/")
        self.send_header("Link", "<http://evil.test/>; rel=preload")
        self.send_header("Content-Length", "0")
        self.end_headers()
    def log_message(self, *a):
        pass
HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
"#;

#[tokio::test]
async fn apps_proxy_drops_dangerous_cookies_and_headers() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let toml = py_toml("ck", "public = true");
    assert_eq!(
        deploy(
            &t,
            &ws,
            "ck",
            &[("app.toml", &toml), ("main.py", COOKIE_APP)],
            ""
        )
        .await
        .status,
        200
    );
    let r = call(&t.public, "GET", "/a/ck/", &[], vec![]).await;
    let cookies: Vec<String> = r
        .headers
        .get_all("set-cookie")
        .iter()
        .map(|v| v.to_str().unwrap().to_string())
        .collect();
    assert_eq!(
        cookies,
        vec!["mine=1; Path=/a/ck/", "mine2=1; path=/a/ck/sub; HttpOnly"],
        "{cookies:?}"
    );
    for h in [
        "clear-site-data",
        "nel",
        "report-to",
        "reporting-endpoints",
        "strict-transport-security",
        "alt-svc",
        "accept-ch",
        "critical-ch",
        "origin-agent-cluster",
    ] {
        assert!(r.headers.get(h).is_none(), "{h}");
    }
    // public apps keep Refresh and Link, private ones lose them
    assert!(r.headers.get("refresh").is_some());
    let toml = py_toml("ckp", "");
    let body = COOKIE_APP.replace("/a/ck/", "/a/ckp/");
    let d = deploy(
        &t,
        &ws,
        "ckp",
        &[("app.toml", &toml), ("main.py", &body)],
        "",
    )
    .await;
    let tok = d.json()["view_token"].as_str().unwrap().to_string();
    let red = call(
        &t.public,
        "GET",
        &format!("/a/ckp/?token={tok}"),
        &[],
        vec![],
    )
    .await;
    let loc = red.headers["location"].to_str().unwrap().to_string();
    let r = call(&t.public, "GET", &loc, &[], vec![]).await;
    assert_eq!(r.status, 200);
    assert!(r.headers.get("refresh").is_none() && r.headers.get("link").is_none());
}

#[tokio::test]
async fn apps_expired_or_paused_private_app_ignores_its_cap_for_cors() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let r = deploy(
        &t,
        &ws,
        "site",
        &[("app.toml", STATIC_TOML), ("index.html", "x")],
        "",
    )
    .await;
    let tok = r.json()["view_token"].as_str().unwrap().to_string();
    let red = call(
        &t.public,
        "GET",
        &format!("/a/site/?token={tok}"),
        &[],
        vec![],
    )
    .await;
    let cap = red.headers["location"].to_str().unwrap().to_string();
    let pf = [
        ("origin", "null"),
        ("access-control-request-method", "POST"),
        ("access-control-request-headers", "x-evil"),
    ];
    let ok = call(&t.public, "OPTIONS", &cap, &pf, vec![]).await;
    assert_eq!(ok.status, 204);
    // fixed list, never a reflection
    assert_eq!(
        ok.headers["access-control-allow-headers"],
        "content-type, accept, x-requested-with, authorization"
    );
    assert!(ok.headers.get_all("vary").iter().any(|v| v == "Origin"));
    // paused
    t.api(&ws, "POST", "/v1/apps/site/stop", vec![]).await;
    let r = call(&t.public, "GET", &cap, &[("origin", "null")], vec![]).await;
    assert_eq!(r.status, 503);
    assert!(r.headers.get("access-control-allow-origin").is_none());
    assert_ne!(
        call(&t.public, "OPTIONS", &cap, &pf, vec![]).await.status,
        204
    );
    t.api(&ws, "POST", "/v1/apps/site/restart", vec![]).await;
    // expired
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE apps SET expires_at='2000-01-01T00:00:00Z'", [])
        .unwrap();
    let r = call(&t.public, "GET", &cap, &[("origin", "null")], vec![]).await;
    assert_eq!(r.status, 410);
    assert!(r.headers.get("access-control-allow-origin").is_none());
    let p = call(&t.public, "OPTIONS", &cap, &pf, vec![]).await;
    assert_eq!(p.status, 410);
    assert!(p.headers.get("access-control-allow-origin").is_none());
}

#[tokio::test]
async fn apps_private_without_a_view_token_hash_has_no_cap() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let r = deploy(
        &t,
        &ws,
        "site",
        &[("app.toml", STATIC_TOML), ("index.html", "x")],
        "",
    )
    .await;
    let tok = r.json()["view_token"].as_str().unwrap().to_string();
    let red = call(
        &t.public,
        "GET",
        &format!("/a/site/?token={tok}"),
        &[],
        vec![],
    )
    .await;
    let cap = red.headers["location"].to_str().unwrap().to_string();
    assert_eq!(call(&t.public, "GET", &cap, &[], vec![]).await.status, 200);
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE apps SET view_token_hash=NULL", [])
        .unwrap();
    let r = call(&t.public, "GET", &cap, &[("origin", "null")], vec![]).await;
    assert_eq!(r.status, 401);
    assert!(r.text().contains("This app is private"));
    assert!(r.headers.get("access-control-allow-origin").is_none());
}

#[tokio::test]
async fn apps_one_deploy_per_workspace_at_a_time() {
    let t = setup();
    let a = t.workspace("A", basic_rights()).await;
    let b = t.workspace("B", basic_rights()).await;
    let files = [("app.toml", STATIC_TOML), ("index.html", "<h1>hi</h1>")];
    let held = t.st.app_lock.lock().await;
    let (first, ()) = tokio::join!(deploy(&t, &a, "site", &files, "?days=7"), async {
        while !t.st.deploys.lock().unwrap().contains(&a.0) {
            tokio::task::yield_now().await;
        }
        let r = deploy(&t, &a, "site2", &files, "?days=7").await;
        assert_eq!(r.status, 429, "{}", r.text());
        assert_eq!(r.json()["error"], "rate_limited");
        assert!(r.text().contains("still running"), "{}", r.text());
        assert!(!t.st.deploys.lock().unwrap().contains(&b.0));
        drop(held);
    });
    assert_eq!(first.status, 200, "{}", first.text());
    assert!(t.st.deploys.lock().unwrap().is_empty());
    let r = deploy(&t, &a, "site", &files, "?days=7").await;
    assert_eq!(r.status, 200, "{}", r.text());
}

/// ORCH-3829 (8): restart and stop need the apps right, as deploy, settings and variables do.
#[tokio::test]
async fn apps_restart_and_stop_need_the_apps_right() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let r = deploy(
        &t,
        &ws,
        "site",
        &[("app.toml", STATIC_TOML), ("index.html", "x")],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    t.st.db
        .lock()
        .unwrap()
        .execute(
            "UPDATE workspaces SET rights=REPLACE(rights,'\"apps\":true','\"apps\":false')",
            [],
        )
        .unwrap();
    for what in ["restart", "stop"] {
        let r = t
            .api(&ws, "POST", &format!("/v1/apps/site/{what}"), vec![])
            .await;
        assert_eq!(r.status, 403, "{what}: {}", r.text());
    }
    let row = orch_publish::db::get_app(&t.st.db.lock().unwrap(), "site")
        .unwrap()
        .unwrap();
    assert_eq!(row.status, "running");
}

/// ORCH-4214: on the private-network address the same holds against that address's own origin.
#[tokio::test]
async fn apps_cookie_writes_on_the_private_address_need_its_own_origin() {
    let t = setup_with(|c| {
        c.private_listen = Some("127.0.0.1:0".into());
        c.private_url = Some("http://publish.internal".into());
        c.frame_url = Some("https://publish-view.test".into());
    });
    let ws = t.workspace("A", all_rights()).await;
    let toml = py_toml("echo", "public = true\nreach = \"private\"");
    let r = deploy(
        &t,
        &ws,
        "echo",
        &[("app.toml", &toml), ("main.py", COOKIE_ECHO_APP)],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    // an open app on the private network: its secret address (the cap path) is where writes go
    let g = call(
        &t.private,
        "GET",
        "/a/echo/",
        &[("host", "publish.internal")],
        vec![],
    )
    .await;
    assert_eq!(g.status, 302);
    let url = format!("{}x", g.headers["location"].to_str().unwrap());
    for (origin, site, want) in [
        ("http://publish.internal", "same-origin", "cookie=session=1"),
        ("https://publish-view.test", "same-site", "cookie="),
        ("https://publish.test", "cross-site", "cookie="),
    ] {
        let hdrs = [
            ("host", "publish.internal"),
            ("cookie", "session=1"),
            ("origin", origin),
            ("sec-fetch-site", site),
        ];
        let r = call(&t.private, "POST", &url, &hdrs, vec![]).await;
        assert_eq!(r.text(), want, "{origin}");
    }
}

/// ORCH-5032: a restart mid-deploy leaves version folders only the start sweep finds.
#[tokio::test]
async fn sweep_at_start_removes_deploy_folders_no_row_names() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let r = deploy(
        &t,
        &ws,
        "site",
        &[("app.toml", STATIC_TOML), ("index.html", "hi")],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    let apps = t.st.cfg.apps_dir.clone();
    let root = apps.join("site");
    let live = || {
        std::fs::read_dir(&root)
            .unwrap()
            .map(|e| e.unwrap().file_name().into_string().unwrap())
            .find(|n| n.starts_with('v') && n != "vdeadbeef")
            .unwrap()
    };
    let live = live();
    let cut = [
        root.join("vdeadbeef"),
        root.join(".step-vdeadbeef"),
        apps.join("never/vabcdefgh"),
    ];
    let other = [
        root.join("data"),
        root.join("notes"),
        // an app with data that no row names: made after the backup an older database came from
        apps.join("newer/data"),
        apps.join("newer/vabcdefgh"),
    ];
    for d in cut.iter().chain(&other) {
        std::fs::create_dir_all(d).unwrap();
        std::fs::write(d.join("x"), "1234").unwrap();
    }
    let now = std::time::SystemTime::now();
    let (count, bytes) = orch_publish::sweep::leftovers_at_start(&t.st, now).await;
    assert_eq!((count, bytes), (3, 12));
    assert!(cut.iter().all(|d| !d.exists()));
    assert!(other.iter().all(|d| d.exists()));
    assert!(root.join(&live).join("index.html").is_file());
}

/// A database that does not fit the folders must not cost any code.
#[tokio::test]
async fn sweep_at_start_keeps_all_code_when_the_database_does_not_fit() {
    let t = setup();
    let apps = t.st.cfg.apps_dir.clone();
    let unnamed = apps.join("old/vabcdefgh");
    std::fs::create_dir_all(&unnamed).unwrap();
    let now = std::time::SystemTime::now();
    // no workspace at all: a new or lost database
    assert_eq!(
        orch_publish::sweep::leftovers_at_start(&t.st, now).await,
        (0, 0)
    );
    assert!(unnamed.exists());
    // the row names a folder that is not there: an older database
    let ws = t.workspace("A", basic_rights()).await;
    let r = deploy(
        &t,
        &ws,
        "site",
        &[("app.toml", STATIC_TOML), ("index.html", "hi")],
        "",
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    t.st.db
        .lock()
        .unwrap()
        .execute(
            "UPDATE apps SET code_dir=?1 WHERE name='site'",
            [apps.join("site/vgoneaway").to_string_lossy()],
        )
        .unwrap();
    let (count, _) = orch_publish::sweep::leftovers_at_start(&t.st, now).await;
    assert_eq!(count, 1, "only the app with no row");
    assert_eq!(
        std::fs::read_dir(apps.join("site"))
            .unwrap()
            .filter(|e| {
                e.as_ref()
                    .unwrap()
                    .file_name()
                    .to_string_lossy()
                    .starts_with('v')
            })
            .count(),
        1
    );
}
