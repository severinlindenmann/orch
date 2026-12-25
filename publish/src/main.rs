use orch_publish::cli::{self, Cmd};
use orch_publish::{
    admin_router, new_state, private_router, public_router, start_background, Config,
};

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    // Arguments first: --help and friends never read settings, write to the data folder or bind a port.
    let cmd = match cli::parse(&args) {
        Ok(c) => c,
        Err(e) => {
            eprintln!("orch-publish: {e}");
            std::process::exit(2);
        }
    };
    let rt = || {
        tokio::runtime::Builder::new_multi_thread()
            .enable_all()
            .build()
            .expect("tokio runtime")
    };
    match cmd {
        Cmd::Help => print!("{}", cli::HELP),
        Cmd::Version => println!("{}", cli::version_text()),
        Cmd::Admin(a) => match rt().block_on(cli::run_admin(a)) {
            Ok(out) => print!("{out}"),
            Err(e) => {
                eprintln!("orch-publish: {e}");
                std::process::exit(1);
            }
        },
        Cmd::Serve { allow_root } => {
            tracing_subscriber::fmt().with_target(false).init();
            if let Err(e) = rt().block_on(serve(allow_root)) {
                eprintln!("orch-publish: {e}");
                std::process::exit(1);
            }
        }
    }
}

async fn bind(addr: &str) -> Result<tokio::net::TcpListener, String> {
    tokio::net::TcpListener::bind(addr)
        .await
        .map_err(|e| format!("cannot listen on {addr}: {e} (is another orch-publish running?)"))
}

async fn serve(allow_root: bool) -> Result<(), String> {
    let sandbox = orch_publish::config::sandbox()?;
    cli::check_root(allow_root, cli::is_root())?;
    let stop_signal = shutdown_signal();
    tokio::pin!(stop_signal);
    let env = |a: &str, b: &str, d: &str| {
        std::env::var(a)
            .or_else(|_| std::env::var(b))
            .unwrap_or_else(|_| d.into())
    };
    let listen = env("ORCH_PUBLISH_LISTEN", "PUBLISH_LISTEN", "127.0.0.1:8102");
    let admin_listen = env(
        "ORCH_PUBLISH_ADMIN_LISTEN",
        "PUBLISH_ADMIN_LISTEN",
        "127.0.0.1:8411",
    );
    // Ports, then the data folder lock, and only then the settings (they may write an admin token): a second copy
    // stops before it touches the data folder.
    // fail closed: the admin page binds only a private address, never a fallback
    let admin_listen = orch_publish::resolve_admin_listen(&admin_listen)?;
    let public = bind(&listen).await?;
    let admin = bind(&admin_listen)
        .await
        .map_err(|e| format!("{e} (admin)"))?;
    let _lock = cli::lock_data_dir(&cli::data_dir_from_env(), "orch-publish")?;
    let cfg = Config::from_env();
    cfg.validate()?;
    if let Some(w) = cfg.frame_same_site_warning() {
        tracing::warn!("{w}");
    }
    // the apps' own variables: the key is there (made on first start) and every value is sealed at rest
    orch_publish::appenv::key(&cfg)?;
    if cfg.env_key_file.starts_with(&cfg.data_dir) {
        tracing::warn!(
            "the app variable key is inside the data folder: a copy of that folder holds the key too. \
             Set ORCH_PUBLISH_ENV_KEY_FILE to a file outside it (see deploy/install.sh)."
        );
    }
    orch_publish::appenv::remove_env_files(&cfg, None);
    let sealed = orch_publish::appenv::seal_old(&cfg)?;
    if sealed > 0 {
        tracing::info!("sealed the variables of {sealed} apps at rest");
    }
    // the private listener is optional: when its interface has no address, private apps stay hidden
    let private_listen = cfg.private_listen.clone().and_then(|l| {
        orch_publish::listen::resolve("ORCH_PUBLISH_PRIVATE_LISTEN", &l)
            .map_err(|e| tracing::error!("{e} Private-network apps stay hidden."))
            .ok()
    });
    let private = match &private_listen {
        Some(l) => match tokio::net::TcpListener::bind(l).await {
            Ok(p) => Some(p),
            Err(e) => {
                tracing::error!("cannot listen on {l}: {e}; private-network apps stay hidden");
                None
            }
        },
        None => None,
    };
    let st = new_state(cfg).map_err(|e| format!("cannot open the data folder: {e}"))?;
    // a stop during the start-up sweep (engine commands that may hang) ends the server at once: no app runs yet
    tokio::select! {
        _ = async {
            orch_publish::sweep_containers_at_start(&st).await;
            orch_publish::sweep_leftovers_at_start(&st).await;
        } => {}
        sig = &mut stop_signal => {
            tracing::info!("orch-publish: {sig} while starting, exiting");
            return Ok(());
        }
    }
    if sandbox == orch_publish::config::Sandbox::Plain {
        tracing::warn!(
            "apps run without a sandbox, with this server's own rights (development only). \
             Set ORCH_PUBLISH_SANDBOX=container on a real server."
        );
    }
    tracing::info!("orch-publish: public {listen}, admin {admin_listen}, app sandbox {sandbox}");
    start_background(st.clone());
    let st_stop = st.clone();
    // with the caller's address: the proxy's question about an own domain is answered only on this machine
    let a = axum::serve(
        public,
        public_router(st.clone()).into_make_service_with_connect_info::<std::net::SocketAddr>(),
    );
    let b = axum::serve(admin, admin_router(st.clone()));
    let c = async {
        match private {
            Some(p) => {
                let _ = axum::serve(p, private_router(st)).await;
            }
            None => std::future::pending::<()>().await,
        }
    };
    // ORCH-3189: on SIGTERM (systemctl stop/restart) or Ctrl-C stop taking requests, stop every app
    // container/unit ourselves (5 s grace, then kill) and exit; without this systemd waited 90 s for the
    // apps' engine clients in our cgroup and then killed them, a gap of 90 s for readers on every rollout.
    tokio::select! {
        _ = async { tokio::join!(a, b, c) } => {}
        sig = &mut stop_signal => {
            tracing::info!("orch-publish: {sig}, stopping the apps");
            match tokio::time::timeout(
                orch_publish::runner::SHUTDOWN_LIMIT,
                st_stop.runner.stop_all(),
            )
            .await
            {
                Ok(n) => tracing::info!("orch-publish: stopped {n} apps, exiting"),
                Err(_) => tracing::warn!("orch-publish: the apps did not all stop in time, exiting"),
            }
        }
    }
    Ok(())
}

/// Listens for SIGTERM and SIGINT from now on (set up before the ports bind, so an early stop is caught too);
/// the returned future ends with the name of the one that came.
fn shutdown_signal() -> impl std::future::Future<Output = &'static str> {
    use tokio::signal::unix::{signal, SignalKind};
    let streams = (
        signal(SignalKind::terminate()),
        signal(SignalKind::interrupt()),
    );
    async move {
        let (Ok(mut term), Ok(mut int)) = streams else {
            tracing::warn!("cannot listen for stop signals; a stop kills the apps the hard way");
            return std::future::pending().await;
        };
        tokio::select! {
            _ = term.recv() => "SIGTERM",
            _ = int.recv() => "SIGINT",
        }
    }
}
