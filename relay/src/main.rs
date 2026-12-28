use orch_relay::cli::{self, Cmd};
use orch_relay::{crypto, push, state};
use std::sync::Arc;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    // Arguments first: --help and friends never read settings, open the data folder or bind a port.
    let cmd = match cli::parse(&args) {
        Ok(c) => c,
        Err(e) => {
            eprintln!("orch-relay: {e}");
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
                eprintln!("orch-relay: {e}");
                std::process::exit(1);
            }
        },
        Cmd::Serve { allow_root } => {
            tracing_subscriber::fmt()
                .with_env_filter(
                    tracing_subscriber::EnvFilter::from_default_env()
                        .add_directive("info".parse().unwrap()),
                )
                .init();
            if let Err(e) = rt().block_on(run(allow_root)) {
                eprintln!("orch-relay: {e}");
                std::process::exit(1);
            }
        }
    }
}

async fn run(allow_root: bool) -> Result<(), String> {
    cli::check_root(allow_root, cli::is_root())?;
    let stop_signal = shutdown_signal();
    let cfg = state::Config::from_env()?;
    let (pub_addr, admin_addr) = (cfg.public_listen.clone(), cfg.admin_listen.clone());
    // Ports before the data folder: a second copy stops here without touching anything.
    let pl = tokio::net::TcpListener::bind(&pub_addr)
        .await
        .map_err(|e| {
            format!("cannot listen on {pub_addr}: {e} (is another orch-relay running?)")
        })?;
    let al = tokio::net::TcpListener::bind(&admin_addr)
        .await
        .map_err(|e| {
            format!("cannot listen on {admin_addr} (admin): {e} (is another orch-relay running?)")
        })?;
    let _lock = cli::lock_data_dir(&cfg.data_dir, "orch-relay")?;
    let key = crypto::load_master_key(&cfg.master_key_file)?;
    let pusher: Arc<dyn push::Pusher> = match &cfg.apns {
        Some(a) => Arc::new(push::ApnsPusher::new(a.clone())),
        None => {
            tracing::info!("APNs push is off (ORCH_RELAY_APNS_KEY_FILE not set)");
            Arc::new(push::NoPush)
        }
    };
    let app = state::App::new(cfg, key, pusher)?;
    orch_relay::spawn_purge(app.clone());
    orch_relay::subs_push::spawn(app.clone());
    orch_relay::idle::spawn(app.clone());
    orch_relay::mcpshared::spawn(app.clone());
    orch_relay::mcptools::spawn(app.clone());
    orch_relay::fed::spawn(app.clone()); // ORCH-3385: pushes texts to partner relays
    tracing::info!("public on {pub_addr}, admin on {admin_addr}");
    orch_relay::serve(pl, al, app, async {
        let sig = stop_signal.await;
        tracing::info!("orch-relay: {sig}, finishing what is under way");
    })
    .await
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
            tracing::warn!("cannot listen for stop signals; a stop cuts requests under way");
            return std::future::pending().await;
        };
        tokio::select! {
            _ = term.recv() => "SIGTERM",
            _ = int.recv() => "SIGINT",
        }
    }
}
