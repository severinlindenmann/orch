//! The sandbox setting is read by one function everywhere (own test binary with one test: it sets process-wide
//! env vars).
use orch_publish::config::{parse_sandbox, sandbox, Sandbox};
use orch_publish::runner::{container_mode, run_step, Runner, Spec, StepCtx};
use orch_publish::{cli, Config};

const NEW: &str = "ORCH_PUBLISH_SANDBOX";
const OLD: &str = "PUBLISH_SANDBOX";

#[tokio::test]
async fn one_reading_of_the_sandbox_setting_and_no_fall_back_to_plain() {
    for (v, want) in [
        ("", Sandbox::Plain),
        ("systemd", Sandbox::Systemd),
        ("container", Sandbox::Container),
    ] {
        assert_eq!(parse_sandbox(v), Ok(want));
    }

    let d = tempfile::tempdir().unwrap();
    std::env::set_var("ORCH_PUBLISH_DATA_DIR", d.path().join("data"));
    std::env::set_var("ORCH_PUBLISH_ADMIN_TOKEN", "t");
    for k in [
        NEW,
        OLD,
        "ORCH_PUBLISH_IDLE_SECS",
        "ORCH_PUBLISH_ALLOW_ROOT",
    ] {
        std::env::remove_var(k);
    }
    assert_eq!(sandbox(), Ok(Sandbox::Plain));

    // the start check, the runner and the settings agree on both names
    for name in [OLD, NEW] {
        std::env::set_var(name, "systemd");
        assert_eq!(sandbox(), Ok(Sandbox::Systemd), "{name}");
        assert!(cli::check_root(false, true).is_ok(), "{name}");
        assert!(!container_mode(), "{name}");
        std::env::set_var(name, "container");
        assert_eq!(sandbox(), Ok(Sandbox::Container), "{name}");
        assert!(cli::check_root(false, true).is_err(), "{name}");
        assert!(container_mode(), "{name}");
        assert_eq!(Config::from_env().idle_secs, 900, "{name}");
        std::env::remove_var(name);
    }
    // the new name wins
    std::env::set_var(OLD, "systemd");
    std::env::set_var(NEW, "container");
    assert_eq!(sandbox(), Ok(Sandbox::Container));
    std::env::remove_var(OLD);

    // a misspelt value starts nothing: no app and no build step
    std::env::set_var(NEW, "Container");
    let ran = d.path().join("ran");
    let cmd = format!("touch '{}'", ran.display());
    let spec = Spec {
        limits: Default::default(),
        dir: d.path().into(),
        start: cmd.clone(),
        port: 1,
        base_path: "/a/x".into(),
        data_dir: d.path().join("app-data"),
        store: "files".into(),
        log: d.path().join("x.log"),
        stack: "python".into(),
        image: None,
        env: vec![],
        env_file: None,
    };
    let runner = Runner::default();
    let e = runner.spawn("x", &spec).await.unwrap_err().to_string();
    assert!(e.contains("'Container'"), "{e}");
    assert!(!runner.is_alive("x"));
    let ctx = StepCtx {
        app: "x",
        stack: "python",
        image: None,
        writable: true,
        port: 1,
        base_path: "/a/x",
        data_dir: &spec.data_dir,
        store: "files",
        secs: 5,
    };
    let (ok, out) = run_step(&cmd, d.path(), &ctx).await;
    assert!(!ok && out.contains("'Container'"), "{out}");
    assert!(!ran.exists());
    std::env::remove_var(NEW);
}
