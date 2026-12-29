//! ORCH-5192: a workspace's own door (workspace/src/orch/mcpshared.py) against this relay and a small real MCP
//! server: refresh, list, call, take away, stop, sign out. The steps are in workspace/tests/mcp_shared_walk.py.
//! Left out of the normal run because it needs uv and the workspace's Python:
//! `cargo test --test mcp_shared_door -- --ignored`
mod common;
#[path = "common/shared_mcp.rs"]
mod shared_mcp;
use shared_mcp::*;

async fn walk(name: &str) {
    let c = Case::new(name).await;
    let root = concat!(env!("CARGO_MANIFEST_DIR"), "/../workspace");
    let out = tokio::process::Command::new("uv")
        .args(["run", "python", "tests/mcp_shared_walk.py"])
        .current_dir(root)
        .env("WALK_RELAY", &c.t.base)
        .env("WALK_ADMIN", &c.t.admin)
        .env("WALK_ADMIN_TOKEN", common::ADMIN)
        .env("WALK_SERVER", name)
        .env("WALK_WS", &c.a.id)
        .env("WALK_KEY", &c.a.token)
        .output()
        .await
        .expect("uv is installed");
    let said = String::from_utf8_lossy(&out.stdout).into_owned();
    println!("{said}");
    let err = String::from_utf8_lossy(&out.stderr);
    assert!(out.status.success(), "{said}\n{err}");
    // the real server got the team sign-in and nothing of the workspace
    let up = c.calls_up();
    assert!(up.len() >= 2, "{} calls arrived", up.len());
    for s in &up {
        assert_eq!(s.headers["authorization"], format!("Bearer {TOKEN}"));
        let all = format!("{:?} {}", s.headers, s.body);
        for own in [c.a.id.as_str(), c.a.token.as_str(), "r_walk"] {
            assert!(!all.contains(own), "{own} reached the real server");
        }
    }
    // the ids in the workspace's log are the relay's
    let ids: Vec<&str> = said
        .lines()
        .filter_map(|l| l.strip_prefix("CALL "))
        .collect();
    let log = c.log().await;
    assert!(ids.len() >= 2);
    for id in ids {
        assert!(
            log.iter().any(|l| l["call"] == id),
            "{id} is not in the relay's log"
        );
    }
    assert!(!said.contains(TOKEN) && !said.contains(RENEWAL));
}

#[tokio::test(flavor = "multi_thread")]
#[ignore = "needs uv and the workspace's Python"]
async fn a_workspace_uses_a_newer_server_through_its_door() {
    walk("crm").await;
}

#[tokio::test(flavor = "multi_thread")]
#[ignore = "needs uv and the workspace's Python"]
async fn a_workspace_uses_an_older_server_through_its_door() {
    walk("tasks").await;
}
