//! The orch-publish program: help never starts a server or writes to the data folder, start checks, admin commands.
mod common;
use common::*;
use orch_publish::cli::{self, Admin, AdminWhat};
use std::future::IntoFuture;
use std::process::{Command, Output};

const BIN: &str = env!("CARGO_BIN_EXE_orch-publish");

fn run(dir: &std::path::Path, args: &[&str], extra: &[(&str, &str)]) -> Output {
    let mut c = Command::new(BIN);
    c.args(args)
        .env_clear()
        .env("HOME", dir)
        .env("ORCH_PUBLISH_DATA_DIR", dir.join("data"))
        .env("ORCH_PUBLISH_ADMIN_TOKEN_FILE", dir.join("no-such-token"));
    for (k, v) in extra {
        c.env(k, v);
    }
    c.output().unwrap()
}

fn text(o: &Output) -> String {
    format!(
        "{}{}",
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    )
}

fn free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port()
}

#[test]
fn help_and_version_print_and_never_touch_the_data_folder() {
    let d = tempfile::tempdir().unwrap();
    for a in ["--help", "-h"] {
        let o = run(d.path(), &[a], &[]);
        assert_eq!(o.status.code(), Some(0), "{}", text(&o));
        let out = String::from_utf8_lossy(&o.stdout);
        assert!(
            out.contains("Usage:") && out.contains("workspaces remove"),
            "{out}"
        );
    }
    let o = run(d.path(), &["--version"], &[]);
    assert_eq!(o.status.code(), Some(0));
    // version and commit, the line the update command compares (ORCH-3049)
    assert_eq!(
        String::from_utf8_lossy(&o.stdout).trim(),
        format!(
            "orch-publish {} ({})",
            env!("CARGO_PKG_VERSION"),
            option_env!("ORCH_RELEASE").unwrap_or("dev")
        )
    );
    // No admin-token file, no apps folder, nothing (the 19 Nov incident).
    assert!(!d.path().join("data").exists());
}

#[test]
fn unknown_arguments_are_refused_without_starting() {
    let d = tempfile::tempdir().unwrap();
    for a in [&["--hepl"][..], &["start"], &["admin", "groups", "list"]] {
        let o = run(d.path(), a, &[]);
        assert_eq!(o.status.code(), Some(2), "{a:?} {}", text(&o));
    }
    assert!(!d.path().join("data").exists());
}

#[test]
fn a_taken_port_stops_the_start_before_the_data_folder() {
    let d = tempfile::tempdir().unwrap();
    let taken = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = taken.local_addr().unwrap().to_string();
    let o = run(
        d.path(),
        &["--allow-root"],
        &[
            ("ORCH_PUBLISH_LISTEN", &format!("127.0.0.1:{}", free_port())),
            ("ORCH_PUBLISH_ADMIN_LISTEN", &addr),
        ],
    );
    assert_eq!(o.status.code(), Some(1), "{}", text(&o));
    assert!(text(&o).contains("cannot listen on"), "{}", text(&o));
    assert!(!d.path().join("data").exists());
}

#[test]
fn a_wrong_sandbox_setting_stops_the_start() {
    // ORCH-4840: a misspelt value once ran every app as a plain process with the server's rights
    let d = tempfile::tempdir().unwrap();
    for (name, value) in [
        ("ORCH_PUBLISH_SANDBOX", "Container"),
        ("ORCH_PUBLISH_SANDBOX", "docker"),
        ("ORCH_PUBLISH_SANDBOX", "systemd "),
        ("PUBLISH_SANDBOX", "Container"),
    ] {
        let o = run(d.path(), &["--allow-root"], &[(name, value)]);
        let t = text(&o);
        assert_eq!(o.status.code(), Some(1), "{name}={value}: {t}");
        assert!(
            t.contains(&format!("'{value}'")) && t.contains("container or systemd"),
            "{t}"
        );
        assert!(!d.path().join("data").exists());
    }
}

#[test]
fn a_data_folder_in_use_stops_the_start_before_any_token_is_written() {
    let d = tempfile::tempdir().unwrap();
    let _held = cli::lock_data_dir(&d.path().join("data"), "orch-publish").unwrap();
    // Port 0: the system picks both ports at the bind itself. `free_port` lets its port go first, and a parallel
    // test took it twice on 22 and 23 Dec ("cannot listen on ... Address already in use", ORCH-4837): the start
    // then stopped at the port, not at the data folder this test is about.
    let o = run(
        d.path(),
        &["--allow-root"],
        &[
            ("ORCH_PUBLISH_LISTEN", "127.0.0.1:0"),
            ("ORCH_PUBLISH_ADMIN_LISTEN", "127.0.0.1:0"),
        ],
    );
    assert_eq!(o.status.code(), Some(1), "{}", text(&o));
    assert!(
        text(&o).contains("in use by another orch-publish"),
        "{}",
        text(&o)
    );
    assert!(!d.path().join("data").join("admin-token").exists());
    assert!(!d.path().join("data").join("apps").exists());
}

#[test]
fn root_is_refused_unless_allowed() {
    assert!(cli::check_root(false, true)
        .unwrap_err()
        .contains("--allow-root"));
}

#[tokio::test]
async fn admin_commands_list_and_remove_with_a_dry_run() {
    let t = setup();
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}", l.local_addr().unwrap());
    tokio::spawn(axum::serve(l, t.admin.clone()).into_future());
    let a = t.workspace("Alpha", basic_rights()).await;
    let b = t.workspace("Beta", basic_rights()).await;
    t.api(&a, "POST", "/v1/files", vector_blob()).await;
    let go = |what, dry_run| {
        cli::run_admin_at(
            Admin {
                what,
                dry_run,
                ..Default::default()
            },
            &url,
            ADMIN,
        )
    };
    let out = go(AdminWhat::WorkspacesList, false).await.unwrap();
    assert!(out.starts_with("2 workspaces"), "{out}");
    assert!(
        out.contains(&format!("{}  Alpha  1 file  0 apps", a.0)),
        "{out}"
    );

    let out = go(AdminWhat::WorkspacesRemove(a.0.clone()), true)
        .await
        .unwrap();
    assert_eq!(
        out,
        format!(
            "Dry run: removing {} (Alpha) would delete 1 file, 0 apps.\n",
            a.0
        )
    );
    assert!(go(AdminWhat::WorkspacesList, false)
        .await
        .unwrap()
        .contains(&a.0));
    let out = go(AdminWhat::WorkspacesRemove(a.0.clone()), false)
        .await
        .unwrap();
    assert!(
        out.starts_with(&format!("Removed {} (Alpha)", a.0)),
        "{out}"
    );
    let out = go(AdminWhat::WorkspacesList, false).await.unwrap();
    assert!(!out.contains(&a.0) && out.contains(&b.0), "{out}");
    assert!(go(AdminWhat::WorkspacesRemove(a.0.clone()), false)
        .await
        .is_err());

    let e = cli::run_admin_at(
        Admin {
            what: AdminWhat::WorkspacesList,
            ..Default::default()
        },
        &url,
        "wrong",
    )
    .await
    .unwrap_err();
    assert!(e.contains("401"), "{e}");
}

/// Starts `orch-publish` and returns once it logged that it serves (its stop handler is installed long before).
/// ORCH-3648: a TCP connect to the port is no proof the server is up: `free_port` lets the port go, and another
/// test in this binary can bind the same port meanwhile (Linux hands a just-freed port out again), so the test
/// once signalled a process that was still starting and died by the default SIGTERM action. A start that lost
/// its port to such a race is retried on a new port.
fn start_server(d: &std::path::Path) -> (std::process::Child, std::sync::mpsc::Receiver<String>) {
    use std::io::BufRead;
    for _ in 0..5 {
        let port = free_port();
        let mut c = Command::new(BIN);
        c.args(["--allow-root"])
            .env_clear()
            .env("HOME", d)
            .env("NO_COLOR", "1")
            .env("ORCH_PUBLISH_DATA_DIR", d.join("data"))
            .env("ORCH_PUBLISH_ADMIN_TOKEN_FILE", d.join("token"))
            .env("ORCH_PUBLISH_ENV_KEY_FILE", d.join("env.key"))
            .env("ORCH_PUBLISH_LISTEN", format!("127.0.0.1:{port}"))
            .env(
                "ORCH_PUBLISH_ADMIN_LISTEN",
                format!("127.0.0.1:{}", free_port()),
            )
            .stdout(std::process::Stdio::piped())
            .stderr(std::process::Stdio::piped());
        let mut child = c.spawn().unwrap();
        // both streams go into one channel, line by line, until the process ends
        let (tx, rx) = std::sync::mpsc::channel();
        let out = child.stdout.take().unwrap();
        let err = child.stderr.take().unwrap();
        let tx2 = tx.clone();
        std::thread::spawn(move || {
            for l in std::io::BufReader::new(out).lines().map_while(Result::ok) {
                let _ = tx.send(l);
            }
        });
        std::thread::spawn(move || {
            for l in std::io::BufReader::new(err).lines().map_while(Result::ok) {
                let _ = tx2.send(l);
            }
        });
        let up = std::time::Instant::now();
        let mut seen = String::new();
        loop {
            match rx.recv_timeout(std::time::Duration::from_millis(50)) {
                Ok(l) => {
                    let ready = l.contains("orch-publish: public ");
                    seen.push_str(&l);
                    seen.push('\n');
                    if ready {
                        assert!(l.contains("app sandbox none"), "{l}");
                        assert!(seen.contains("apps run without a sandbox"), "{seen}");
                        return (child, rx);
                    }
                }
                Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {}
                // both streams closed: the process ended
                Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                    let st = child.wait().unwrap();
                    if seen.contains("cannot listen on") {
                        break; // lost its port to a parallel test: try a new one
                    }
                    panic!("server ended at start ({st}): {seen}");
                }
            }
            if up.elapsed() > std::time::Duration::from_secs(20) {
                let _ = child.kill();
                panic!("never served: {seen}");
            }
        }
    }
    panic!("no free port after 5 tries");
}

#[test]
fn sigterm_stops_the_server_within_seconds() {
    // ORCH-3189: `systemctl stop/restart` sends SIGTERM; the server stops its apps itself and exits, instead of
    // systemd waiting its 90 s stop timeout and killing it
    let d = tempfile::tempdir().unwrap();
    let (mut child, lines) = start_server(d.path());
    let t = std::time::Instant::now();
    let killed = Command::new("kill")
        .args(["-TERM", &child.id().to_string()])
        .status()
        .unwrap();
    assert!(killed.success());
    let st = loop {
        if let Some(st) = child.try_wait().unwrap() {
            break st;
        }
        assert!(
            t.elapsed() < std::time::Duration::from_secs(10),
            "still running {:?} after SIGTERM",
            t.elapsed()
        );
        std::thread::sleep(std::time::Duration::from_millis(50));
    };
    // the reader threads end at EOF, which closes the channel
    let t: String = lines.iter().map(|l| l + "\n").collect();
    assert_eq!(st.code(), Some(0), "{st}: {t}");
    assert!(t.contains("SIGTERM, stopping the apps"), "{t}");
}
