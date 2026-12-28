//! #5703: deleting an app in container mode never waits for the helper container (own test binary with one test: it
//! sets process-wide env vars). The engine is a script: its helper waits like one that still fetches its image.
mod common;
use common::*;
use std::os::unix::fs::PermissionsExt;
use std::time::Duration;

const ENGINE: &str = r#"#!/bin/sh
[ "$1" = run ] || exit 0
echo run >> "$(dirname "$0")/ran"
while [ ! -e "$(dirname "$0")/image" ]; do sleep 0.05; done
for a in "$@"; do
  case "$a" in type=bind,src=*) d="${a#type=bind,src=}"; chmod -R u+rwX "${d%,dst=/x}" ;; esac
done
"#;

fn gone(apps: &std::path::Path) -> usize {
    let names = std::fs::read_dir(apps).unwrap().flatten();
    names
        .filter(|e| e.file_name().to_string_lossy().starts_with(".gone-"))
        .count()
}

#[tokio::test]
async fn a_delete_answers_while_the_helper_image_is_still_fetched() {
    let d = tempfile::tempdir().unwrap();
    let engine = d.path().join("docker");
    std::fs::write(&engine, ENGINE).unwrap();
    std::fs::set_permissions(&engine, std::fs::Permissions::from_mode(0o755)).unwrap();
    std::env::set_var("ORCH_PUBLISH_DOCKER", &engine);
    std::env::set_var("ORCH_PUBLISH_SANDBOX", "container");
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let toml = "name = \"site\"\nstack = \"static\"\n";
    let files = || bundle(&[("app.toml", toml), ("index.html", "hi")]);
    let apps = t.st.cfg.apps_dir.clone();
    let delete = || {
        let call = t.api(&ws, "DELETE", "/v1/apps/site", vec![]);
        tokio::time::timeout(Duration::from_secs(20), call)
    };

    // a static app holds nothing of another user: no helper at all
    assert_eq!(
        t.api(&ws, "PUT", "/v1/apps/site", files()).await.status,
        200
    );
    let r = delete().await.expect("the delete waited for the image");
    assert_eq!(r.status, 204, "{}", r.text());
    assert_eq!(gone(&apps), 0);
    assert!(!d.path().join("ran").exists());

    // a folder the server may not empty (as one an app closed): answered at once, cleared afterwards
    assert_eq!(
        t.api(&ws, "PUT", "/v1/apps/site", files()).await.status,
        200
    );
    let closed = apps.join("site/closed");
    std::fs::create_dir(&closed).unwrap();
    std::fs::write(closed.join("f"), "x").unwrap();
    std::fs::set_permissions(&closed, std::fs::Permissions::from_mode(0o500)).unwrap();
    let r = delete().await.expect("the delete waited for the image");
    assert_eq!(r.status, 204, "{}", r.text());
    assert!(!apps.join("site").exists());
    // the name is free again meanwhile
    assert_eq!(
        t.api(&ws, "PUT", "/v1/apps/site", files()).await.status,
        200
    );

    std::fs::write(d.path().join("image"), "").unwrap();
    for _ in 0..200 {
        if gone(&apps) == 0 {
            break;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    assert_eq!(gone(&apps), 0, "the folder was not cleared afterwards");
    assert!(apps.join("site").exists());
}
