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
    cli::check_root(allow_root, cli::is_root())?;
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
    orch_publish::sweep_containers_at_start(&st).await;
    tracing::info!("orch-publish: public {listen}, admin {admin_listen}");
    start_background(st.clone());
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
    let _ = tokio::join!(a, b, c);
    Ok(())
}
