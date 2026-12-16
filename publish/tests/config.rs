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

#[test]
fn frame_url_must_be_a_bare_address_with_its_own_name() {
    use orch_publish::config::parse_frame_url;
    let pub_url = "https://publish.example.com";
    assert_eq!(parse_frame_url("", pub_url).unwrap(), None);
    assert_eq!(
        parse_frame_url(" https://View.Example.NET/ ", pub_url)
            .unwrap()
            .as_deref(),
        Some("https://view.example.net")
    );
    assert_eq!(
        parse_frame_url("https://view.example.net:8443", pub_url)
            .unwrap()
            .as_deref(),
        Some("https://view.example.net:8443")
    );
    for bad in [
        "view.example.net",            // no scheme
        "http://view.example.net",     // http on an https server
        "https://publish.example.com", // the public address itself
        "https://Publish.Example.com.",
        "https://view.example.net/frame", // a path
        "https://u@view.example.net",     // user info
        "https://203.0.113.10",           // an IP address
        "https://localhost",              // no dot
        "https://vi_ew.example.net",      // not a host name
    ] {
        assert!(parse_frame_url(bad, pub_url).is_err(), "{bad} was taken");
    }
    // a sub-domain of the public address's domain is allowed (owner, 15 Dec: no new domain)
    assert_eq!(
        parse_frame_url("https://view.example.com", pub_url)
            .unwrap()
            .as_deref(),
        Some("https://view.example.com")
    );
    // a test server on http may have an http frame address
    assert!(parse_frame_url("http://view.frames.test", "http://publish.test").is_ok());
}

#[test]
fn a_frame_address_that_is_an_app_host_stops_the_start() {
    let mut c = Config::new("/tmp/x".into(), "t".into());
    c.public_url = "https://publish.example.com".into();
    c.frame_url = Some("https://view.example.net".into());
    assert!(c.validate().is_ok());
    assert!(!c.frame_shares_domain());
    c.app_hosts = vec![orch_publish::config::AppHost {
        host: "travel.example.net".into(),
        app: "travel".into(),
        workspace: "ws".into(),
    }];
    assert!(
        c.validate().is_ok(),
        "another name on the same domain is fine"
    );
    // the frame then shares its domain with an app host: it never clears that domain's cookies
    assert!(c.frame_shares_domain());
    c.app_hosts[0].host = "view.example.net".into();
    assert!(c.validate().is_err());
    let mut c = Config::new("/tmp/x".into(), "t".into());
    c.frame_error = Some("ORCH_PUBLISH_FRAME_URL 'x' is not an address".into());
    assert!(c.validate().is_err());
}

/// ORCH-4214: a frame address on the public address's domain starts, with a warning that names the domain and
/// recommends a domain of its own; a separate domain starts without one.
#[test]
fn a_frame_address_on_the_same_domain_warns_at_start() {
    let mut c = Config::new("/tmp/x".into(), "t".into());
    c.public_url = "https://publish.example.com".into();
    assert!(c.frame_same_site_warning().is_none());
    c.frame_url = Some("https://view.example.net".into());
    assert!(c.frame_same_site_warning().is_none());
    c.frame_url = Some("https://publish-view.example.com".into());
    assert!(c.validate().is_ok());
    let w = c.frame_same_site_warning().unwrap();
    assert!(
        w.contains("example.com") && w.contains("domain of its own"),
        "{w}"
    );
}
