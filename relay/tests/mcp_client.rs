//! The client description of an MCP sign-in (ORCH-4620): contracts/vectors/mcp-return-v1.json against the real route.
use orch_relay::push::FakePusher;
use orch_relay::state::{App, Config};
use serde_json::Value;
use std::future::IntoFuture;
use std::sync::Arc;

fn vectors() -> Value {
    serde_json::from_str(include_str!("../../contracts/vectors/mcp-return-v1.json")).unwrap()
}

async fn relay(dir: &std::path::Path, origin: &str) -> String {
    let cfg = Config {
        public_listen: String::new(),
        admin_listen: String::new(),
        data_dir: dir.to_path_buf(),
        master_key_file: dir.join("master.key"),
        admin_token: "admin-token-for-tests-0123456789abcdef".into(),
        public_url: origin.into(),
        install_ref: "develop".into(),
        apns: None,
        update_note: dir.join("update-note.json"),
    };
    let app = App::new(cfg, [7u8; 32], Arc::new(FakePusher::default())).unwrap();
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let base = format!("http://{}", l.local_addr().unwrap());
    tokio::spawn(
        axum::serve(
            l,
            orch_relay::api::router(app)
                .into_make_service_with_connect_info::<std::net::SocketAddr>(),
        )
        .into_future(),
    );
    base
}

#[tokio::test]
async fn the_description_names_this_relay_and_not_the_host_asked() {
    for v in vectors()["relay"].as_array().unwrap() {
        let dir = tempfile::tempdir().unwrap();
        let at = relay(dir.path(), v["base"].as_str().unwrap()).await;
        let r = reqwest::Client::new()
            .get(format!("{at}{}", v["path"].as_str().unwrap()))
            .header("Host", "evil.example")
            .send()
            .await
            .unwrap();
        assert_eq!(r.status(), 200);
        assert_eq!(r.headers()["content-type"], "application/json");
        assert_eq!(r.headers()["cache-control"], "public, max-age=300");
        assert_eq!(r.json::<Value>().await.unwrap(), v["document"]);
    }
}

#[tokio::test]
async fn odd_addresses_and_a_relay_without_https_have_none() {
    let v = vectors();
    let dir = tempfile::tempdir().unwrap();
    let at = relay(dir.path(), "https://relay.example.org").await;
    for p in v["relay_404"].as_array().unwrap() {
        let r = reqwest::get(format!("{at}{}", p.as_str().unwrap())).await;
        assert_eq!(r.unwrap().status(), 404, "{p}");
    }
    let dir = tempfile::tempdir().unwrap();
    let at = relay(dir.path(), "http://relay.example.org").await;
    let p = v["relay"][0]["path"].as_str().unwrap();
    assert_eq!(
        reqwest::get(format!("{at}{p}")).await.unwrap().status(),
        404
    );
}
