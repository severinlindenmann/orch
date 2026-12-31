use std::path::PathBuf;

#[derive(Clone, Debug)]
pub struct Config {
    pub data_dir: PathBuf,
    pub apps_dir: PathBuf,
    pub public_url: String,
    /// Optional private-network listener (address to bind) and its URL; both or neither.
    pub private_listen: Option<String>,
    pub private_url: Option<String>,
    pub max_file_mb: u64,
    /// Largest file behind a plain download link (`rawfiles`, ORCH-5069): not a setting, tests lower it.
    pub raw_max_mb: u64,
    /// Upload bodies (files and app bundles) held in memory at the same time, over all workspaces (ORCH-4008).
    pub uploads_at_once: usize,
    /// How long an upload waits for its turn before the answer "busy" (503).
    pub upload_wait_ms: u64,
    /// A whole upload body at most this long; a slow or stalled one gives its turn back (408).
    pub upload_secs: u64,
    /// Seconds an upload may send nothing before it is ended (408).
    pub upload_idle_secs: u64,
    /// Slowest average upload speed in KB/s once past `upload_grace_secs` (else 408, checked on the clock), so a
    /// trickle of bytes cannot hold a turn for the whole `upload_secs`; 0 = no floor. Lower it for honest slow
    /// uplinks (32 KB/s is about 0.26 Mbit/s).
    pub upload_min_kbps: u64,
    pub upload_grace_secs: u64,
    /// Uploads one workspace may read at the same time (a further one gets 429 before its body is read). Kept
    /// well below `uploads_at_once` so a few workspaces cannot hold every turn: `from_env` caps it at a quarter.
    pub uploads_per_workspace: usize,
    /// Per workspace: most files, most stored file bytes and most apps (ORCH-4008; 0 = no limit).
    pub workspace_max_files: i64,
    pub workspace_max_mb: u64,
    pub workspace_max_apps: i64,
    pub default_days: i64,
    pub max_days: i64,
    pub admin_token: String,
    /// The admin token could not be read or saved: `validate` stops the start with it (fail closed).
    pub admin_token_error: Option<String>,
    /// The key that seals the apps' own variables at rest (ORCH-2590): `ORCH_PUBLISH_ENV_KEY_FILE`, default
    /// `<data dir>/app-env.key`, made on first use.
    pub env_key_file: PathBuf,
    /// The key that seals app backups (ORCH-5269): `ORCH_PUBLISH_BACKUP_KEY_FILE`, default `app-backup.key` next to
    /// `env_key_file`. The operator keeps a copy off this server: without it no backup opens.
    pub backup_key_file: PathBuf,
    /// Memory all apps with an operator limit may have together, in MB (`ORCH_PUBLISH_APPS_MEMORY_MB`).
    pub apps_memory_mb: u32,
    /// A backup or restore never leaves less free disk than this (`ORCH_PUBLISH_BACKUP_MIN_FREE_MB`).
    pub backup_min_free_mb: u64,
    pub port_lo: u16,
    pub port_hi: u16,
    pub health_secs: u64,
    /// Seconds without a request before a non-static app sleeps (0 = never). Default 900 in container mode.
    pub idle_secs: u64,
    /// How often the sleep sweeper looks for idle apps.
    pub sleep_sweep_secs: u64,
    pub build_secs: u64,
    pub test_secs: u64,
    pub install_url: String,
    pub install_ref: String,
    /// Who runs this server, shown on the start page (all optional; nothing shown when the name is empty).
    pub operator_name: Option<String>,
    pub operator_role: Option<String>,
    /// http(s) link behind the operator's name.
    pub operator_url: Option<String>,
    /// Apps with a host name of their own (ORCH_PUBLISH_APP_HOSTS), set only by the operator (ORCH-2646).
    /// The app's reach picks the listener: public on the public one, private on the private-network one
    /// (ORCH-4443), each with the same link check.
    pub app_hosts: Vec<AppHost>,
    /// A refused ORCH_PUBLISH_APP_HOSTS: `validate` stops the start with it (fail closed).
    pub app_hosts_error: Option<String>,
    /// The server's public addresses (ORCH_PUBLISH_DOMAIN_IPS). Set: a workspace may give its own app a domain
    /// whose DNS points at exactly these (ORCH-3268, `domains`). Empty: own domains are off.
    pub domain_ips: Vec<std::net::IpAddr>,
    /// Names no workspace may take (ORCH_PUBLISH_DOMAIN_RESERVED): a name, or `.example.com` for all below it.
    pub domain_reserved: Vec<String>,
    /// A refused ORCH_PUBLISH_DOMAIN_* setting: `validate` stops the start with it (fail closed).
    pub domain_error: Option<String>,
    /// The note the server's once-a-day look for a newer version leaves (`update`); read only.
    pub update_note: PathBuf,
    /// Big files in an S3 store (ORCH_PUBLISH_S3_*, ORCH-4026). None: everything stays on this disk.
    pub s3: Option<crate::s3::S3Config>,
    /// A refused ORCH_PUBLISH_S3_* setting: `validate` stops the start with it (fail closed).
    pub s3_error: Option<String>,
    /// The origin the safe preview frame of HTML pages runs on (ORCH_PUBLISH_FRAME_URL, ORCH-4147), e.g.
    /// `https://view.example.net`: another host name than the public URL, so the frame may have an origin of its own
    /// (embedded YouTube and Vimeo players need one) and still cannot reach the file page or its key. None: the
    /// frame stays on the public URL with an opaque origin (embedded video players stay blank).
    pub frame_url: Option<String>,
    /// A refused ORCH_PUBLISH_FRAME_URL: `validate` stops the start with it (fail closed).
    pub frame_error: Option<String>,
}

/// One app served on its own host name: its own origin, so it runs without the shared-origin sandbox.
/// Bound to the app's name AND the workspace that owns it: if another workspace owns that name later,
/// the host answers nothing.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AppHost {
    pub host: String,
    pub app: String,
    pub workspace: String,
}

/// `host=app@workspace, host2=app2@workspace2` (commas or white space between entries).
pub fn parse_app_hosts(spec: &str, public_url: &str) -> Result<Vec<AppHost>, String> {
    let bad = |e: &str, why: &str| {
        Err(format!(
            "ORCH_PUBLISH_APP_HOSTS entry '{e}' {why} (form: travel.example.com=travel@<workspace id>)."
        ))
    };
    let public_host = url_host(public_url);
    let mut out: Vec<AppHost> = Vec::new();
    for e in spec
        .split(|c: char| c == ',' || c.is_whitespace())
        .filter(|e| !e.is_empty())
    {
        let Some((host, rest)) = e.split_once('=') else {
            return bad(e, "has no '='");
        };
        let Some((app, ws)) = rest.split_once('@') else {
            return bad(e, "names no workspace after '@'");
        };
        let Some(host) = host_name(host) else {
            return bad(e, "has no valid host name");
        };
        if host == public_host {
            return bad(e, "uses the publish server's own host name");
        }
        if out.iter().any(|h| h.host == host) {
            return bad(e, "names a host twice");
        }
        if app.is_empty() || ws.is_empty() {
            return bad(e, "needs an app name and a workspace id");
        }
        out.push(AppHost {
            host,
            app: app.to_string(),
            workspace: ws.to_string(),
        });
    }
    Ok(out)
}

/// A DNS host name in lower case without the trailing dot: at least two labels of letters, digits and `-`.
pub fn host_name(raw: &str) -> Option<String> {
    let host = raw.trim_end_matches('.').to_ascii_lowercase();
    let label_ok = |l: &str| {
        !l.is_empty()
            && l.len() <= 63
            && !l.starts_with('-')
            && !l.ends_with('-')
            && l.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
    };
    (host.len() <= 253 && host.contains('.') && host.split('.').all(label_ok)).then_some(host)
}

/// `ORCH_PUBLISH_DOMAIN_IPS`: the server's public IP addresses, separated by commas or white space.
pub fn parse_domain_ips(spec: &str) -> Result<Vec<std::net::IpAddr>, String> {
    let mut out = Vec::new();
    for e in words(spec) {
        let ip: std::net::IpAddr = e.parse().map_err(|_| {
            format!("ORCH_PUBLISH_DOMAIN_IPS entry '{e}' is not an IP address (form: 203.0.113.10, 2001:db8::10).")
        })?;
        let ip = ip.to_canonical();
        if ip.is_unspecified() || ip.is_loopback() || ip.is_multicast() {
            return Err(format!(
                "ORCH_PUBLISH_DOMAIN_IPS entry '{e}' is not an address other computers reach this server on."
            ));
        }
        if !out.contains(&ip) {
            out.push(ip);
        }
    }
    Ok(out)
}

/// `ORCH_PUBLISH_DOMAIN_RESERVED`: host names (`relay.example.com`) and suffixes (`.example.com`: the name and
/// every name below it), separated by commas or white space.
pub fn parse_domain_reserved(spec: &str) -> Result<Vec<String>, String> {
    words(spec)
        .map(|e| {
            let name = host_name(e.strip_prefix('.').unwrap_or(e)).ok_or_else(|| {
                format!("ORCH_PUBLISH_DOMAIN_RESERVED entry '{e}' is not a host name (form: relay.example.com or .example.com).")
            })?;
            Ok(if e.starts_with('.') {
                format!(".{name}")
            } else {
                name
            })
        })
        .collect()
}

fn words(spec: &str) -> impl Iterator<Item = &str> {
    spec.split(|c: char| c == ',' || c.is_whitespace())
        .filter(|e| !e.is_empty())
}

/// ORCH_PUBLISH_<k> first, then PUBLISH_<k>.
pub(crate) fn var(k: &str) -> Option<String> {
    std::env::var(format!("ORCH_PUBLISH_{k}"))
        .or_else(|_| std::env::var(format!("PUBLISH_{k}")))
        .ok()
}

/// What app processes run in (`ORCH_PUBLISH_SANDBOX`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Sandbox {
    /// Empty or unset: child processes with the server's own rights (development and tests).
    Plain,
    Systemd,
    Container,
}

impl std::fmt::Display for Sandbox {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            Sandbox::Plain => "none",
            Sandbox::Systemd => "systemd",
            Sandbox::Container => "container",
        })
    }
}

/// Only the exact values count: a misspelt one is an error, never "no sandbox" (ORCH-4840).
pub fn parse_sandbox(v: &str) -> Result<Sandbox, String> {
    match v {
        "" => Ok(Sandbox::Plain),
        "systemd" => Ok(Sandbox::Systemd),
        "container" => Ok(Sandbox::Container),
        _ => Err(format!(
            "ORCH_PUBLISH_SANDBOX is '{v}': set it to container or systemd, or leave it empty to run apps without a sandbox (development only)."
        )),
    }
}

/// The one place that reads the sandbox setting, with the same two names as `var`. A value that is not valid
/// text is refused too, where `var` would take it as unset.
pub fn sandbox() -> Result<Sandbox, String> {
    let v = std::env::var_os("ORCH_PUBLISH_SANDBOX")
        .or_else(|| std::env::var_os("PUBLISH_SANDBOX"))
        .unwrap_or_default();
    parse_sandbox(&v.to_string_lossy())
}

/// A number setting. One that does not parse is logged by its name (never its value) and the default is used.
fn env_or<T: std::str::FromStr + std::fmt::Display>(k: &str, d: T) -> T {
    let Some(v) = var(k).filter(|v| !v.trim().is_empty()) else {
        return d;
    };
    v.trim().parse().unwrap_or_else(|_| {
        tracing::warn!("ORCH_PUBLISH_{k} is not a valid number, so the default {d} is used. Write digits only.");
        d
    })
}

impl Config {
    pub fn new(data_dir: PathBuf, admin_token: String) -> Self {
        Config {
            apps_dir: data_dir.join("apps"),
            env_key_file: data_dir.join("app-env.key"),
            backup_key_file: data_dir.join("app-backup.key"),
            apps_memory_mb: 4096,
            backup_min_free_mb: 5120,
            data_dir,
            public_url: "https://publish.severin.io".into(),
            private_listen: None,
            private_url: None,
            max_file_mb: 100,
            raw_max_mb: 200,
            uploads_at_once: 4,
            upload_wait_ms: 5_000,
            upload_secs: 900,
            upload_idle_secs: 30,
            upload_min_kbps: 32,
            upload_grace_secs: 30,
            uploads_per_workspace: 1,
            workspace_max_files: 2_000,
            workspace_max_mb: 5_120,
            workspace_max_apps: 20,
            default_days: 7,
            max_days: 90,
            admin_token,
            admin_token_error: None,
            port_lo: 9100,
            port_hi: 9199,
            health_secs: 20,
            idle_secs: 0,
            sleep_sweep_secs: 30,
            build_secs: 300,
            test_secs: 120,
            install_url: "https://raw.githubusercontent.com/severinlindenmann/orch/main/install.sh"
                .into(),
            install_ref: "main".into(),
            operator_name: None,
            operator_role: None,
            operator_url: None,
            app_hosts: Vec::new(),
            app_hosts_error: None,
            domain_ips: Vec::new(),
            domain_reserved: Vec::new(),
            domain_error: None,
            update_note: crate::update::NOTE_FILE.into(),
            s3: None,
            s3_error: None,
            frame_url: None,
            frame_error: None,
        }
    }

    /// Reads PUBLISH_* env. Admin token: PUBLISH_ADMIN_TOKEN, else the file PUBLISH_ADMIN_TOKEN_FILE
    /// (default /etc/orch-publish/admin-token), else a new one in `<data dir>/admin-token`.
    pub fn from_env() -> Self {
        let data_dir =
            PathBuf::from(var("DATA_DIR").unwrap_or_else(|| "/var/lib/orch-publish".into()));
        let (token, token_error) = match admin_token(&data_dir) {
            Ok(t) => (t, None),
            Err(e) => (String::new(), Some(e)),
        };
        let mut c = Config::new(data_dir, token);
        c.admin_token_error = token_error;
        if let Some(a) = var("APPS_DIR") {
            c.apps_dir = PathBuf::from(a);
        }
        if let Some(k) = var("ENV_KEY_FILE").filter(|k| !k.trim().is_empty()) {
            c.env_key_file = PathBuf::from(k.trim());
            c.backup_key_file = c.env_key_file.with_file_name("app-backup.key");
        }
        if let Some(k) = var("BACKUP_KEY_FILE").filter(|k| !k.trim().is_empty()) {
            c.backup_key_file = PathBuf::from(k.trim());
        }
        c.apps_memory_mb = env_or("APPS_MEMORY_MB", c.apps_memory_mb);
        c.backup_min_free_mb = env_or("BACKUP_MIN_FREE_MB", c.backup_min_free_mb).min(1 << 40);
        c.public_url = var("PUBLIC_ORIGIN")
            .or_else(|| var("PUBLIC_URL"))
            .unwrap_or(c.public_url)
            .trim_end_matches('/')
            .to_string();
        c.private_listen = var("PRIVATE_LISTEN").filter(|v| !v.trim().is_empty());
        c.private_url = var("PRIVATE_URL")
            .map(|v| v.trim().trim_end_matches('/').to_string())
            .filter(|v| !v.is_empty());
        c.max_file_mb = env_or("MAX_FILE_MB", c.max_file_mb);
        c.uploads_at_once = env_or("UPLOADS_AT_ONCE", c.uploads_at_once).max(1);
        c.upload_wait_ms = env_or("UPLOAD_WAIT_MS", c.upload_wait_ms);
        c.upload_secs = env_or("UPLOAD_SECS", c.upload_secs).max(1);
        c.upload_idle_secs = env_or("UPLOAD_IDLE_SECS", c.upload_idle_secs).max(1);
        c.upload_min_kbps = env_or("UPLOAD_MIN_KBPS", c.upload_min_kbps).min(1 << 30);
        // at least 1 s: with no grace time an upload whose first bytes are not already there would get 408
        c.upload_grace_secs = env_or("UPLOAD_GRACE_SECS", c.upload_grace_secs).clamp(1, 3600);
        c.uploads_per_workspace = env_or("UPLOADS_PER_WORKSPACE", c.uploads_per_workspace)
            .clamp(1, (c.uploads_at_once / 4).max(1));
        c.workspace_max_files = env_or("WORKSPACE_MAX_FILES", c.workspace_max_files);
        c.workspace_max_mb = env_or("WORKSPACE_MAX_MB", c.workspace_max_mb).min(1 << 40);
        c.workspace_max_apps = env_or("WORKSPACE_MAX_APPS", c.workspace_max_apps);
        c.default_days = env_or("DEFAULT_DAYS", c.default_days);
        c.max_days = env_or("MAX_DAYS", c.max_days);
        c.health_secs = env_or("HEALTH_SECS", c.health_secs);
        // scale to zero: only in container mode (default 15 min), 0 = never
        c.idle_secs = if crate::runner::container_mode() {
            env_or("IDLE_SECS", 900)
        } else {
            0
        };
        c.sleep_sweep_secs = env_or("SLEEP_SWEEP_SECS", c.sleep_sweep_secs).max(1);
        // ORCH_INSTALL_REF (git ref of the orch repo the onboarding scripts install from)
        if let Ok(r) = std::env::var("ORCH_INSTALL_REF") {
            if !r.is_empty() {
                c.install_ref = r;
            }
        }
        c.install_url = format!(
            "https://raw.githubusercontent.com/severinlindenmann/orch/{}/install.sh",
            c.install_ref
        );
        c.install_url = var("INSTALL_URL").unwrap_or(c.install_url);
        let text = |k: &str| {
            var(k)
                .map(|v| v.trim().to_string())
                .filter(|v| !v.is_empty())
        };
        c.operator_name = text("OPERATOR_NAME");
        c.operator_role = text("OPERATOR_ROLE");
        c.operator_url =
            text("OPERATOR_URL").filter(|u| u.starts_with("https://") || u.starts_with("http://"));
        match parse_app_hosts(&var("APP_HOSTS").unwrap_or_default(), &c.public_url) {
            Ok(h) => c.app_hosts = h,
            Err(e) => c.app_hosts_error = Some(e),
        }
        match parse_domain_ips(&var("DOMAIN_IPS").unwrap_or_default()) {
            Ok(ips) => c.domain_ips = ips,
            Err(e) => c.domain_error = Some(e),
        }
        match parse_domain_reserved(&var("DOMAIN_RESERVED").unwrap_or_default()) {
            Ok(r) => c.domain_reserved = r,
            Err(e) => c.domain_error = Some(e),
        }
        match parse_frame_url(&var("FRAME_URL").unwrap_or_default(), &c.public_url) {
            Ok(u) => c.frame_url = u,
            Err(e) => c.frame_error = Some(e),
        }
        match crate::s3::from_env(var) {
            Ok(s) => c.s3 = s,
            Err(e) => c.s3_error = Some(e),
        }
        if let Some(r) = var("APP_PORTS").filter(|r| !r.trim().is_empty()) {
            let range = r
                .split_once('-')
                .and_then(|(a, b)| Some((a.trim().parse().ok()?, b.trim().parse().ok()?)));
            match range {
                Some((a, b)) => (c.port_lo, c.port_hi) = (a, b),
                None => tracing::warn!(
                    "ORCH_PUBLISH_APP_PORTS is not a port range (form: 9100-9199), so the default {}-{} is used.",
                    c.port_lo,
                    c.port_hi
                ),
            }
        }
        c
    }

    /// Startup check: the private-network listener and its URL are set together or not at all.
    pub fn validate(&self) -> Result<(), String> {
        if let Some(e) = &self.admin_token_error {
            return Err(e.clone());
        }
        if let Some(e) = &self.app_hosts_error {
            return Err(e.clone());
        }
        if let Some(e) = &self.domain_error {
            return Err(e.clone());
        }
        if let Some(e) = &self.s3_error {
            return Err(e.clone());
        }
        if let Some(e) = &self.frame_error {
            return Err(e.clone());
        }
        if let Some(f) = self.frame_host() {
            let taken = self.app_hosts.iter().any(|a| a.host == f)
                || self
                    .private_url
                    .as_deref()
                    .is_some_and(|u| url_host(u) == f);
            if taken {
                return Err(format!("ORCH_PUBLISH_FRAME_URL: '{f}' is already an app host name or the private address; give the preview frame a name of its own."));
            }
        }
        if let Some(u) = self.private_url.as_deref() {
            let ph = url_host(u);
            if self.app_hosts.iter().any(|a| a.host == ph) {
                return Err(format!("ORCH_PUBLISH_APP_HOSTS: '{ph}' is the private address of this server; give the app a name of its own."));
            }
        }
        if self.private_listen.is_some() != self.private_url.is_some() {
            return Err("ORCH_PUBLISH_PRIVATE_LISTEN and ORCH_PUBLISH_PRIVATE_URL must be set together or not at all.".into());
        }
        if let (Some(l), Some(u)) = (&self.private_listen, &self.private_url) {
            if !crate::listen::valid_form(l) {
                return Err("ORCH_PUBLISH_PRIVATE_LISTEN must be an IP address and port on the private network, or a private-network interface and port such as wt0:8410 (not 0.0.0.0, not a public address).".into());
            }
            if u.trim_end_matches('/') == self.public_url.trim_end_matches('/') {
                return Err("ORCH_PUBLISH_PRIVATE_URL must differ from the public URL.".into());
            }
        }
        Ok(())
    }
    /// Host[:port] that requests on the private listener must carry (default port from the scheme).
    pub fn private_authority(&self) -> Option<(String, u16)> {
        let u = self.private_url.as_deref()?;
        let (scheme, rest) = u.split_once("://").unwrap_or(("http", u));
        let auth = rest.split('/').next().unwrap_or("");
        let dflt = if scheme == "https" { 443 } else { 80 };
        Some(split_authority(auth, dflt))
    }
    /// The app entry for a request's Host header (lower case, port and a trailing dot ignored).
    pub fn app_host(&self, host_header: &str) -> Option<&AppHost> {
        if self.app_hosts.is_empty() {
            return None;
        }
        let (h, _) = split_authority(host_header, 443);
        let h = h.trim_end_matches('.');
        self.app_hosts.iter().find(|a| a.host == h)
    }
    /// Host name of the preview frame's own address, when there is one (ORCH-4147).
    pub fn frame_host(&self) -> Option<String> {
        self.frame_url.as_deref().map(url_host)
    }
    /// True when a request's Host header names the preview frame's own address (port and trailing dot ignored).
    pub fn is_frame_host(&self, host_header: &str) -> bool {
        let Some(f) = self.frame_host() else {
            return false;
        };
        let (h, _) = split_authority(host_header, 443);
        h.trim_end_matches('.') == f
    }
    /// True when a Host header names something below the frame address (`x.view.example.com`): such a name
    /// answers nothing, so nothing of publish answers next to the frame (ORCH-4147).
    pub fn is_near_frame_host(&self, host_header: &str) -> bool {
        let Some(f) = self.frame_host() else {
            return false;
        };
        let (h, _) = split_authority(host_header, 443);
        h.trim_end_matches('.').ends_with(&format!(".{f}"))
    }
    /// True when the frame address shares its domain with another name this server answers on: the public
    /// address, the private address or an app host name (ORCH-4147). Then the frame never clears the domain's
    /// cookies, which those names' visitors still need.
    pub fn frame_shares_domain(&self) -> bool {
        let Some(f) = self.frame_host() else {
            return false;
        };
        let site = site_of(&f);
        site == site_of(&self.public_host())
            || self.app_hosts.iter().any(|a| site_of(&a.host) == site)
            || self
                .private_url
                .as_deref()
                .is_some_and(|u| site_of(&url_host(u)) == site)
    }
    /// The start warning for a frame address on the same site as a name this server answers on (ORCH-4214), else
    /// None. Writes from the frame to apps lose their cookies (apps.rs), but shared HTML there can still set cookies
    /// for the whole domain; only a separate domain stops that.
    pub fn frame_same_site_warning(&self) -> Option<String> {
        if !self.frame_shares_domain() {
            return None;
        }
        let f = self.frame_host()?;
        Some(format!(
            "ORCH_PUBLISH_FRAME_URL: '{f}' is on the same domain as this server ({}). Shared pages in the preview \
             frame can set cookies for that whole domain, and other services on it that count on SameSite cookies \
             against forged writes must check Origin. Writes to apps from the frame lose their cookies. Safer: give \
             the frame a domain of its own (https://view.other-domain.net).",
            site_of(&f)
        ))
    }
    /// Origin of the public URL (`https://publish.example.com`, no path, no default port).
    pub fn public_origin(&self) -> String {
        origin_of(&self.public_url)
    }
    /// Host name of the public URL (lower case, no port).
    pub fn public_host(&self) -> String {
        url_host(&self.public_url)
    }
    /// The host name an app is served on, when the operator gave it one (and the workspace matches).
    pub fn host_of(&self, app: &str, workspace: &str) -> Option<&str> {
        self.app_hosts
            .iter()
            .find(|a| a.app == app && a.workspace == workspace)
            .map(|a| a.host.as_str())
    }
    /// Largest accepted upload body: cap + 64 KiB header + 36 bytes overhead.
    pub fn raw_max_bytes(&self) -> u64 {
        self.raw_max_mb * 1024 * 1024
    }
    pub fn max_blob_bytes(&self) -> usize {
        // the longest header and, for OPF2, its start and a 16 byte tag per 1 MB piece (crypto.md)
        (self.max_file_mb * (1024 * 1024 + 16) + 64 * 1024 + 84) as usize
    }
    pub fn blobs_dir(&self) -> PathBuf {
        self.data_dir.join("files")
    }
    /// code of one version of an app: <apps dir>/<name>/<version>
    pub fn app_root(&self, name: &str) -> PathBuf {
        self.apps_dir.join(name)
    }
    pub fn app_data_dir(&self, name: &str) -> PathBuf {
        self.apps_dir.join(name).join("data")
    }
    pub fn log_path(&self, name: &str) -> PathBuf {
        self.data_dir.join("logs").join(format!("{name}.log"))
    }
}

/// The admin token, or the sentence the start stops with (ORCH-5028): a token file that is there but cannot be read
/// or is empty never falls through to another token, which would lock the admin out without a word.
fn admin_token(data_dir: &std::path::Path) -> Result<String, String> {
    if let Some(t) = var("ADMIN_TOKEN").filter(|t| !t.trim().is_empty()) {
        return Ok(t.trim().to_string());
    }
    let named = var("ADMIN_TOKEN_FILE").filter(|f| !f.trim().is_empty());
    let file = PathBuf::from(
        named
            .as_deref()
            .map_or("/etc/orch-publish/admin-token", str::trim),
    );
    let own = data_dir.join("admin-token");
    match read_token(&file)? {
        Some(t) => return Ok(t),
        None if named.is_some() => tracing::warn!(
            "the admin token file {} (ORCH_PUBLISH_ADMIN_TOKEN_FILE) does not exist, so the token in {} is used",
            file.display(),
            own.display()
        ),
        None => {}
    }
    if let Some(t) = read_token(&own)? {
        return Ok(t);
    }
    let t = crate::util::rand_token("", 32);
    std::fs::create_dir_all(data_dir)
        .and_then(|_| crate::util::write_private(&own, t.as_bytes()))
        .map_err(|e| {
            format!(
                "the admin token cannot be saved to {}: {e}. Make the folder writable for the service user, or free disk space.",
                own.display()
            )
        })?;
    eprintln!("orch-publish: admin token written to {}", own.display());
    Ok(t)
}

/// None = no such file.
fn read_token(file: &std::path::Path) -> Result<Option<String>, String> {
    match std::fs::read_to_string(file) {
        Ok(t) if t.trim().is_empty() => Err(format!(
            "the admin token file {} is empty. Write a long random text into it, or delete it.",
            file.display()
        )),
        Ok(t) => Ok(Some(t.trim().to_string())),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(format!(
            "the admin token file {} cannot be read: {e}. Make it readable for the service user.",
            file.display()
        )),
    }
}

/// Lower-case host of a URL (scheme, port and path dropped).
pub fn url_host(url: &str) -> String {
    url.split_once("://")
        .map_or(url, |(_, r)| r)
        .split('/')
        .next()
        .map(|a| split_authority(a, 443).0)
        .unwrap_or_default()
}

/// `scheme://host[:port]` of a URL, lower case, without a path and without the scheme's default port.
pub fn origin_of(url: &str) -> String {
    let (scheme, rest) = url.split_once("://").unwrap_or(("https", url));
    let scheme = scheme.to_ascii_lowercase();
    let dflt = if scheme == "http" { 80 } else { 443 };
    let (h, p) = split_authority(rest.split('/').next().unwrap_or(""), dflt);
    if p == dflt {
        format!("{scheme}://{h}")
    } else {
        format!("{scheme}://{h}:{p}")
    }
}

/// The site of a host name as a browser groups it, simplified to its last two labels (`a.b.example.com` ->
/// `example.com`). Under a two-part public suffix (`x.co.uk`) this is too wide: it then says "same site" more often.
pub fn site_of(host: &str) -> String {
    let h = host.trim_end_matches('.').to_ascii_lowercase();
    let labels: Vec<&str> = h.split('.').collect();
    if labels.len() <= 2 {
        return h;
    }
    labels[labels.len() - 2..].join(".")
}

/// `ORCH_PUBLISH_FRAME_URL` (ORCH-4147): the preview frame's own address, as its origin. Empty: none. It must be
/// a bare https address (http only when the public URL is http too, for a test server) with another host name
/// than the public URL. Another domain is safer; a sub-domain of the same domain works too (owner, 15 Dec: no new
/// domain): the frame then shares the browser process and same-site cookies with that domain, but it still cannot
/// read the file page, its key or its storage (another origin).
pub fn parse_frame_url(spec: &str, public_url: &str) -> Result<Option<String>, String> {
    let u = spec.trim();
    if u.is_empty() {
        return Ok(None);
    }
    let bad = |why: &str| {
        Err(format!(
            "ORCH_PUBLISH_FRAME_URL '{u}' {why} (form: https://view.example.net, a host name other than the public address)."
        ))
    };
    let Some((scheme, rest)) = u.split_once("://") else {
        return bad("is not an address");
    };
    let scheme = scheme.to_ascii_lowercase();
    let public_http = public_url.to_ascii_lowercase().starts_with("http://");
    if scheme != "https" && !(scheme == "http" && public_http) {
        return bad("must start with https://");
    }
    let (auth, path) = rest.split_once('/').unwrap_or((rest, ""));
    if !path.is_empty() || auth.contains(['@', '?', '#']) || auth.is_empty() {
        return bad("must be only a scheme and a host name, without a path");
    }
    let (host, _) = split_authority(auth, 443);
    let host = host.trim_end_matches('.').to_string();
    let name_ok = host.contains('.')
        && host
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'.' || b == b'-')
        && host
            .rsplit('.')
            .next()
            .is_some_and(|l| l.bytes().any(|b| b.is_ascii_alphabetic()));
    if !name_ok {
        return bad("needs a host name (letters, digits, dots and hyphens; not an IP address)");
    }
    if host == url_host(public_url) {
        return bad("is the public address itself; the frame needs a host name of its own");
    }
    Ok(Some(origin_of(&format!("{scheme}://{auth}"))))
}

/// Lower-case host and port of an authority; a missing port becomes `dflt`.
pub fn split_authority(a: &str, dflt: u16) -> (String, u16) {
    let a = a.to_ascii_lowercase();
    if let Some(r) = a.strip_prefix('[') {
        if let Some((h, p)) = r.split_once(']') {
            let port = p
                .strip_prefix(':')
                .and_then(|p| p.parse().ok())
                .unwrap_or(dflt);
            return (format!("[{h}]"), port);
        }
    }
    match a.rsplit_once(':') {
        Some((h, p)) if p.parse::<u16>().is_ok() => (h.to_string(), p.parse().unwrap()),
        _ => (a, dflt),
    }
}

/// 100.64/10, 10/8, 172.16/12, 192.168/16, fd00::/8 or loopback (local runs). Never unspecified.
/// Startup check for the admin listener (see `listen`): loopback or private-network address, or the
/// interface form `wt0:8411`. Returns the address to bind; anything else stops the service.
pub fn resolve_admin_listen(listen: &str) -> Result<String, String> {
    crate::listen::resolve("ORCH_PUBLISH_ADMIN_LISTEN", listen)
}

/// Same rule without the resolving step, for callers that only need yes or no.
pub fn check_admin_listen(listen: &str) -> Result<(), String> {
    resolve_admin_listen(listen).map(|_| ())
}
