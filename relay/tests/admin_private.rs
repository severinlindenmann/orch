//! The admin page stays private: the admin listener only takes loopback or private-network
//! addresses, a missing private address stops the server (no fallback), and the public
//! listener answers no admin path.
mod common;
use orch_relay::state::check_admin_listen;

#[test]
fn admin_listen_takes_only_private_addresses() {
    for ok in [
        "127.0.0.1:8412",
        "100.73.196.187:8412",
        "10.0.0.5:1",
        "172.16.0.1:8412",
        "192.168.1.2:8412",
        "[::1]:8412",
        "[fd00::1]:8412",
    ] {
        assert!(check_admin_listen(ok).is_ok(), "{ok} should be accepted");
    }
    for bad in [
        "0.0.0.0:8412",
        "[::]:8412",
        "2.24.146.133:8412",
        "8.8.8.8:8412",
        "100.128.0.1:8412",
        "localhost:8412",
        "hostinger-vps.nb.severin.io:8412",
        "",
        "8412",
    ] {
        assert!(check_admin_listen(bad).is_err(), "{bad} should be refused");
    }
}

/// Start the real server with this admin address and every other setting good; returns what it said when it stopped.
/// A server that starts all the same (a fallback to another address) fails the test after 20 seconds.
fn refused_start(admin_listen: &str) -> String {
    let d = tempfile::tempdir().unwrap();
    std::fs::write(d.path().join("master.key"), [7u8; 32]).unwrap();
    let log = d.path().join("log");
    let mut child = std::process::Command::new(env!("CARGO_BIN_EXE_orch-relay"))
        .arg("--allow-root")
        .env_clear()
        .env("HOME", d.path())
        .env("ORCH_RELAY_DATA_DIR", d.path().join("data"))
        .env("ORCH_RELAY_ADMIN_TOKEN", common::ADMIN)
        .env("ORCH_RELAY_MASTER_KEY_FILE", d.path().join("master.key"))
        .env("ORCH_RELAY_LISTEN", "127.0.0.1:0")
        .env("ORCH_RELAY_ADMIN_LISTEN", admin_listen)
        .stdout(std::process::Stdio::null())
        .stderr(std::fs::File::create(&log).unwrap())
        .spawn()
        .unwrap();
    let t0 = std::time::Instant::now();
    let status = loop {
        if let Some(s) = child.try_wait().unwrap() {
            break s;
        }
        if t0.elapsed().as_secs() >= 20 {
            child.kill().unwrap();
            child.wait().unwrap();
            panic!("the server started without its private address {admin_listen}");
        }
        std::thread::sleep(std::time::Duration::from_millis(20));
    };
    let said = std::fs::read_to_string(&log).unwrap();
    assert_eq!(status.code(), Some(1), "{said}");
    assert!(
        !d.path().join("data").exists(),
        "stopped before the data folder"
    );
    said
}

#[test]
fn missing_private_address_stops_the_server() {
    // the private network is down: its interface is not there
    let said = refused_start("no-such-if9:0");
    assert!(said.contains("no private IPv4 address"), "{said}");
    // A machine with non-local binding on (Linux net.ipv4.ip_nonlocal_bind = 1, as on the orch edge
    // test server) lets any address bind by design, so the second check says nothing there.
    if std::fs::read_to_string("/proc/sys/net/ipv4/ip_nonlocal_bind").is_ok_and(|v| v.trim() == "1")
    {
        eprintln!("non-local binding is on here: skipped");
        return;
    }
    // an address of the private range this machine does not have
    let said = refused_start("100.127.255.254:0");
    assert!(
        said.contains("cannot listen on 100.127.255.254:0") && said.contains("(admin)"),
        "{said}"
    );
}

#[tokio::test]
async fn public_listener_has_no_admin_paths() {
    let t = common::start().await;
    for p in [
        "/admin",
        "/admin/",
        "/admin/api/workspaces",
        "/admin/api/phones",
    ] {
        let r = t.http.get(format!("{}{}", t.base, p)).send().await.unwrap();
        assert_eq!(
            r.status().as_u16(),
            404,
            "public {p} answered {}",
            r.status()
        );
    }
}

#[test]
fn interface_form_takes_the_private_address_at_start() {
    use orch_relay::listen::resolve_with;
    use std::net::Ipv4Addr;
    let wt0 = |n: &str| match n {
        "wt0" => vec![Ipv4Addr::new(100, 73, 196, 187)],
        "eth0" => vec![Ipv4Addr::new(2, 24, 146, 133)],
        _ => vec![],
    };
    assert_eq!(
        resolve_with("V", "wt0:8412", wt0).unwrap(),
        "100.73.196.187:8412"
    );
    // a public interface, a missing one (private network down) and a host name all stop the service
    let e = resolve_with("V", "eth0:8412", wt0).unwrap_err();
    assert!(e.contains("no private IPv4 address"), "{e}");
    assert!(resolve_with("V", "wt1:8412", wt0).is_err());
    assert!(resolve_with("V", "hostinger-vps.nb.severin.io:8412", wt0).is_err());
    assert!(resolve_with("V", "wt0:port", wt0).is_err());
    assert!(resolve_with("V", "wt0", wt0).is_err());
}

#[cfg(unix)]
#[test]
fn interface_form_reads_the_real_loopback() {
    let lo = ["lo", "lo0"]
        .into_iter()
        .find(|n| !orch_relay::listen::interface_ipv4(n).is_empty())
        .expect("a loopback interface");
    assert_eq!(check_admin_listen(&format!("{lo}:8412")), Ok(()));
    assert!(check_admin_listen("no-such-if9:8412").is_err());
}

#[test]
fn admin_command_never_sends_the_token_to_a_host_name() {
    use orch_relay::listen::client_addr_with;
    use std::net::Ipv4Addr;
    let wt0 = |n: &str| match n {
        "wt0" => vec![Ipv4Addr::new(100, 73, 196, 187)],
        _ => vec![],
    };
    assert_eq!(
        client_addr_with("V", "wt0:8412", wt0).unwrap(),
        "100.73.196.187:8412"
    );
    assert_eq!(
        client_addr_with("V", "0.0.0.0:8412", wt0).unwrap(),
        "127.0.0.1:8412"
    );
    assert_eq!(
        client_addr_with("V", "[::]:8412", wt0).unwrap(),
        "[::1]:8412"
    );
    // private network down, or a host name: refuse instead of a name lookup
    assert!(client_addr_with("V", "wt1:8412", wt0).is_err());
    assert!(client_addr_with("V", "relay.severin.io:8412", wt0).is_err());
}

#[cfg(unix)]
#[test]
fn admin_command_resolves_the_interface_form_from_its_env_file() {
    use orch_relay::cli::{admin_target, Admin};
    let lo = ["lo", "lo0"]
        .into_iter()
        .find(|n| !orch_relay::listen::interface_ipv4(n).is_empty())
        .expect("a loopback interface");
    let dir = tempfile::tempdir().unwrap();
    let env = dir.path().join("env");
    let target = |listen: &str| {
        std::fs::write(
            &env,
            format!("ORCH_RELAY_ADMIN_LISTEN={listen}\nORCH_RELAY_ADMIN_TOKEN=t0k\n"),
        )
        .unwrap();
        admin_target(&Admin {
            env_file: Some(env.clone()),
            ..Default::default()
        })
    };
    let (url, _) = target(&format!("{lo}:8412")).unwrap();
    assert_eq!(url, "http://127.0.0.1:8412");
    let e = target("no-such-if9:8412").unwrap_err();
    assert!(e.contains("no private IPv4 address"), "{e}");
}

/// ORCH-4843: nothing may frame the admin page, and only its own files and its own inline script run.
#[tokio::test]
async fn admin_page_is_shut_in() {
    let t = common::start().await;
    let get = |p: &str| t.http.get(format!("{}{p}", t.admin)).send();
    let r = get("/admin").await.unwrap();
    assert_eq!(r.status(), 200);
    let csp = r.headers()["content-security-policy"]
        .to_str()
        .unwrap()
        .to_string();
    assert!(csp.contains("frame-ancestors 'none'") && csp.contains("default-src 'none'"));
    assert!(!csp.contains("unsafe"), "{csp}");
    let page = r.text().await.unwrap();
    // every inline script is named in the policy; a <script> with other attributes would not be
    assert_eq!(
        page.matches("<script>").count(),
        csp.matches("'sha256-").count()
    );
    assert_eq!(
        page.matches("<script").count(),
        page.matches("<script>").count() + page.matches("<script src=").count()
    );
    for p in ["/admin", "/admin/kit.js", "/admin/api/workspaces", "/nope"] {
        let r = get(p).await.unwrap();
        assert_eq!(r.headers()["x-frame-options"], "DENY", "{p}");
        assert_eq!(r.headers()["x-content-type-options"], "nosniff", "{p}");
        assert_eq!(r.headers()["referrer-policy"], "no-referrer", "{p}");
    }
}
