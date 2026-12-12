//! Defaults of the scale-to-zero and upload settings (own test binary: it sets process-wide env vars).
use orch_publish::Config;

#[test]
fn idle_secs_default_by_mode() {
    let d = tempfile::tempdir().unwrap();
    std::env::set_var("ORCH_PUBLISH_DATA_DIR", d.path());
    std::env::set_var("ORCH_PUBLISH_ADMIN_TOKEN", "t");
    std::env::remove_var("ORCH_PUBLISH_IDLE_SECS");
    std::env::remove_var("ORCH_PUBLISH_SANDBOX");
    assert_eq!(Config::from_env().idle_secs, 0);
    std::env::set_var("ORCH_PUBLISH_SANDBOX", "container");
    assert_eq!(Config::from_env().idle_secs, 900);
    std::env::set_var("ORCH_PUBLISH_IDLE_SECS", "60");
    assert_eq!(Config::from_env().idle_secs, 60);
    std::env::set_var("ORCH_PUBLISH_IDLE_SECS", "0");
    assert_eq!(Config::from_env().idle_secs, 0);
    // other modes never sleep, whatever the setting
    std::env::set_var("ORCH_PUBLISH_IDLE_SECS", "60");
    std::env::set_var("ORCH_PUBLISH_SANDBOX", "systemd");
    assert_eq!(Config::from_env().idle_secs, 0);
    std::env::remove_var("ORCH_PUBLISH_SANDBOX");
    assert_eq!(Config::from_env().idle_secs, 0);

    // ORCH-4008 upload settings: a workspace's share stays at most a quarter of the server's turns
    let c = Config::from_env();
    assert_eq!((c.uploads_at_once, c.uploads_per_workspace), (4, 1));
    assert_eq!((c.upload_min_kbps, c.upload_grace_secs), (32, 30));
    std::env::set_var("ORCH_PUBLISH_UPLOADS_PER_WORKSPACE", "4");
    assert_eq!(Config::from_env().uploads_per_workspace, 1);
    std::env::set_var("ORCH_PUBLISH_UPLOADS_AT_ONCE", "8");
    assert_eq!(Config::from_env().uploads_per_workspace, 2);
    std::env::set_var("ORCH_PUBLISH_UPLOADS_PER_WORKSPACE", "0");
    assert_eq!(Config::from_env().uploads_per_workspace, 1);
    std::env::set_var("ORCH_PUBLISH_UPLOAD_MIN_KBPS", "0");
    assert_eq!(Config::from_env().upload_min_kbps, 0);
    for k in [
        "UPLOADS_PER_WORKSPACE",
        "UPLOADS_AT_ONCE",
        "UPLOAD_MIN_KBPS",
    ] {
        std::env::remove_var(format!("ORCH_PUBLISH_{k}"));
    }
}
