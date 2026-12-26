//! An app's own domain, set by the workspace that owns the app (ORCH-3268, part 1 of ORCH-3167).
//!
//! Off until the operator names the server's public addresses (`ORCH_PUBLISH_DOMAIN_IPS`). Then a workspace
//! stores one domain per app. The name is the app's only after two DNS checks: a TXT entry with a code that
//! only this workspace gets for this name (proof that the workspace controls the name, so nobody takes a
//! name that merely points at this server), and addresses that are exactly this server's. From then on the
//! server serves the app on that name (`route`). The proxy in front gets https for a name only after it
//! asked here (`ask`): yes only for a verified name of a live public app whose DNS points here right now.
//! Nothing here trusts a header a visitor can set.
use crate::config::{host_name, split_authority, AppHost};
use crate::db::{self, DomainRow, Workspace};
use crate::err::{ApiError, ApiResult};
use crate::{util, State};
use axum::extract::{ConnectInfo, Query, Request, State as St};
use axum::http::{header, StatusCode};
use axum::response::{IntoResponse, Response};
use serde_json::{json, Value};
use std::net::{IpAddr, SocketAddr};

/// A workspace's own "check again" looks the name up at most this often.
const RECHECK_SECS: i64 = 5;
/// The proxy's question looks a name up at most this often; in between the last answer stands.
const ASK_SECS: i64 = 60;
const LOOKUP_SECS: u64 = 5;
/// The TXT proof of a verified name is looked up again at most this often (ORCH-3687): by the hourly sweep, or
/// by the proxy's question or "check again" when it is due.
pub const PROOF_SECS: i64 = 6 * 3600;
/// After this many proof lookups in a row that miss it, the name is no longer the app's: a domain that lapsed
/// or changed hands stops serving the old app (about half a day of a missing entry or a broken resolver is fine).
pub const PROOF_MISSES: i64 = 3;
/// A workspace stores at most this many new names an hour: each new name costs the server a DNS lookup.
pub const NEW_NAMES_PER_HOUR: usize = 20;

/// Counts one new name for the workspace, or says to wait when it stored too many in the last hour.
fn count_new_name(st: &State, workspace: &str) -> ApiResult<()> {
    let now = chrono::Utc::now().timestamp();
    let mut all = st.domain_names.lock().unwrap();
    all.retain(|_, v| {
        v.retain(|t| now - t < 3600);
        !v.is_empty()
    });
    let seen = all.entry(workspace.to_string()).or_default();
    if seen.len() >= NEW_NAMES_PER_HOUR {
        return Err(ApiError::new(
            429,
            "rate_limited",
            "This workspace added many new domain names in the last hour. Try again in an hour.",
        ));
    }
    seen.push(now);
    Ok(())
}

pub fn enabled(st: &State) -> bool {
    !st.cfg.domain_ips.is_empty()
}

fn off() -> ApiError {
    ApiError::forbidden(
        "This publish server has own domains turned off. Ask its operator to turn them on.",
    )
}

/// True for `name` itself and every name below it.
fn at_or_below(host: &str, name: &str) -> bool {
    !name.is_empty() && (host == name || host.ends_with(&format!(".{name}")))
}

/// Names a workspace can never take: the server's own names and everything below them, names the operator
/// gave to apps (`ORCH_PUBLISH_APP_HOSTS`) and the operator's list (`ORCH_PUBLISH_DOMAIN_RESERVED`).
fn reserved(st: &State, host: &str) -> bool {
    let cfg = &st.cfg;
    at_or_below(host, &cfg.public_host())
        || cfg
            .private_url
            .as_deref()
            .is_some_and(|u| at_or_below(host, &crate::config::url_host(u)))
        || cfg.app_hosts.iter().any(|h| h.host == host)
        // the preview frame's address and every name below it (ORCH-4147)
        || cfg.frame_host().is_some_and(|f| at_or_below(host, &f))
        || cfg
            .domain_reserved
            .iter()
            .any(|r| match r.strip_prefix('.') {
                Some(suffix) => at_or_below(host, suffix),
                None => host == r,
            })
}

/// The domain a workspace typed, as stored: lower case, no trailing dot; a name, never an address or a link.
fn valid(st: &State, raw: &str) -> ApiResult<String> {
    let raw = raw.trim();
    let host = host_name(raw).filter(|h| {
        // a last label of digits only is an IP address, not a name
        h.rsplit('.')
            .next()
            .is_some_and(|l| l.bytes().any(|b| b.is_ascii_alphabetic()))
    });
    let Some(host) = host else {
        return Err(ApiError::invalid(
            "Write the domain as a name like travel.example.com: letters, digits, dots and hyphens only, no https:// and no path.",
        ));
    };
    if reserved(st, &host) {
        return Err(ApiError::invalid(
            "That domain is kept for the publish server itself. Pick another one.",
        ));
    }
    Ok(host)
}

/// DNS answers for tests, by name.
#[derive(Default, Debug)]
pub struct FixedDns {
    pub addrs: std::collections::HashMap<String, Vec<IpAddr>>,
    pub txt: std::collections::HashMap<String, Vec<String>>,
    /// Proof names whose lookup fails (no resolver answers).
    pub txt_fail: std::collections::HashSet<String>,
}

/// The DNS name that holds the proof for `host`.
pub fn proof_name(host: &str) -> String {
    format!("_orch-publish.{host}")
}

/// The TXT value that proves `workspace` controls `host`: made from the server's own key, so it cannot be
/// guessed, is different for every workspace and name, and needs no storage.
pub fn proof_value(st: &State, host: &str, workspace: &str) -> String {
    let mac = util::hmac_sha256(
        &st.app_key,
        format!("own-domain\n{host}\n{workspace}").as_bytes(),
    );
    let hex: String = mac[..16].iter().map(|b| format!("{b:02x}")).collect();
    format!("orch-publish={hex}")
}

/// The values of the name's proof entry: the test table when one is set, else DNS. None when no resolver
/// answered: that says nothing about the name.
async fn proof_values(st: &State, host: &str) -> Option<Vec<String>> {
    let name = proof_name(host);
    let fixed = st.dns_fixed.lock().unwrap().as_ref().map(|t| {
        (!t.txt_fail.contains(&name)).then(|| t.txt.get(&name).cloned().unwrap_or_default())
    });
    match fixed {
        Some(v) => v,
        None => crate::dnstxt::txt_answer(&name).await,
    }
}

/// True when `values` hold `workspace`'s code for `host`.
fn holds(st: &State, values: &[String], host: &str, workspace: &str) -> bool {
    let want = proof_value(st, host, workspace);
    values.iter().any(|v| util::ct_eq(v.trim(), &want))
}

/// Whether the name's proof entry holds this workspace's code; None when no resolver answered.
async fn proven(st: &State, d: &DomainRow) -> Option<bool> {
    let values = proof_values(st, &d.host).await?;
    Some(holds(st, &values, &d.host, &d.workspace))
}

/// What `free_if_moved` found.
#[derive(PartialEq)]
enum Moved {
    /// Nothing changed: no other app holds the name, or its entry does not show a move.
    No,
    /// The other app lost the name.
    Freed,
    /// The entry holds this workspace's code and the holder's too: the holder keeps the name.
    BothCodes,
}

const TAKEN_BOTH: &str = "That domain is already used by another app: its TXT entry holds that app's code next to yours. If the name is yours now, take the other code out of the TXT entry, then try again.";

/// When `host` is verified for another app, and its proof entry now holds `workspace`'s code but not the
/// holder's, the holder loses the name (ORCH-3687): whoever controls the DNS now made that entry, so the name
/// changed hands. Two lookups must agree (a partial answer never moves a name). Costs TXT lookups only while
/// another app holds the name.
async fn free_if_moved(st: &State, host: &str, app: &str, workspace: &str) -> ApiResult<Moved> {
    let holder = db::get_domain(&st.db.lock().unwrap(), host)?
        .filter(|o| o.verified_at.is_some() && o.app != app);
    let Some(holder) = holder else {
        return Ok(Moved::No);
    };
    for _ in 0..2 {
        let Some(values) = proof_values(st, host).await else {
            return Ok(Moved::No);
        };
        if !holds(st, &values, host, workspace) {
            return Ok(Moved::No);
        }
        if holds(st, &values, host, &holder.workspace) {
            return Ok(Moved::BothCodes);
        }
    }
    let msg = format!(
        "{host} is no longer this app's: another workspace proved with its own TXT entry that it holds the name now."
    );
    let n = db::drop_domain_verified(&st.db.lock().unwrap(), &holder, &util::now(), &msg)?;
    if n > 0 {
        tracing::warn!(host = %host, app = %holder.app, workspace = %holder.workspace, to = %workspace,
            "own domain: proof moved to another workspace, name taken from the app");
    }
    Ok(if n > 0 { Moved::Freed } else { Moved::No })
}

/// Addresses the name resolves to: the test table when one is set, else the system resolver (which follows
/// a CNAME). The trailing dot stops the resolver from trying the machine's own search domains.
async fn lookup(st: &State, host: &str) -> Vec<IpAddr> {
    if let Some(table) = st.dns_fixed.lock().unwrap().as_ref() {
        return table.addrs.get(host).cloned().unwrap_or_default();
    }
    let found = tokio::time::timeout(
        std::time::Duration::from_secs(LOOKUP_SECS),
        tokio::net::lookup_host(format!("{host}.:443")),
    )
    .await;
    match found {
        Ok(Ok(addrs)) => addrs.map(|a| a.ip()).collect(),
        _ => Vec::new(),
    }
}

fn list(ips: &[IpAddr]) -> String {
    ips.iter()
        .map(IpAddr::to_string)
        .collect::<Vec<_>>()
        .join(" and ")
}

/// What is wrong with the name's DNS, as one sentence that says what to do; None when every address it
/// resolves to is one of this server's.
pub fn problem(want: &[IpAddr], host: &str, found: &[IpAddr]) -> Option<String> {
    let mut found: Vec<IpAddr> = found.iter().map(IpAddr::to_canonical).collect();
    found.sort();
    found.dedup();
    if found.is_empty() {
        return Some(format!(
            "{host} has no DNS entry yet. Add one that points to {}; a new entry can take up to an hour to show.",
            list(want)
        ));
    }
    let other: Vec<IpAddr> = found
        .iter()
        .filter(|ip| !want.contains(ip))
        .copied()
        .collect();
    if other.is_empty() {
        return None;
    }
    Some(format!(
        "{host} points to {}, not only to this server. Change its DNS so that it points to {} and nothing else.",
        list(&other),
        list(want)
    ))
}

fn age_secs(at: &str) -> Option<i64> {
    let t = chrono::NaiveDateTime::parse_from_str(at, "%Y-%m-%dT%H:%M:%SZ").ok()?;
    Some((chrono::Utc::now().naive_utc() - t).num_seconds())
}

const TAKEN: &str =
    "That domain is already used by another app. Remove it there first, or pick another one.";

/// True when the TXT proof of a verified name is due for another lookup: never looked up, looked up
/// `PROOF_SECS` ago or longer, or at a time far in the future (the clock was set back).
fn proof_due(d: &DomainRow) -> bool {
    d.verified_at.is_some()
        && d.proof_checked_at
            .as_deref()
            .and_then(age_secs)
            .is_none_or(|a| !(-PROOF_SECS..PROOF_SECS).contains(&a))
}

/// Claims the proof lookup of a verified name: only one of several checks at the same time (the sweep, the
/// proxy's question, "check again") looks it up, so one resolver hiccup costs at most one miss.
fn claim_proof(st: &State, d: &DomainRow) -> ApiResult<bool> {
    let n = st.db.lock().unwrap().execute(
        "UPDATE app_domains SET proof_checked_at=?4
         WHERE app=?1 AND host=?2 AND workspace=?3 AND verified_at IS NOT NULL AND proof_checked_at IS ?5",
        rusqlite::params![d.app, d.host, d.workspace, util::now(), d.proof_checked_at],
    )?;
    Ok(n == 1)
}

/// Checks the name's DNS and stores the answer, unless the last check is younger than `min_age` seconds.
/// A name that is not verified yet needs the workspace's proof first (and may take the name over from an app
/// whose proof is gone); a verified one its addresses, and its proof again when that is due. After
/// `PROOF_MISSES` proof lookups in a row that miss it, the name is no longer verified and nothing is served
/// on it. A lookup no resolver answered counts neither way. `by_owner`: the workspace's own store or "check
/// again", which also looks a missed proof up at once (found, the problem clears; missing, it counts nothing).
/// Returns the row as it is now (None: it was removed or replaced meanwhile).
async fn check(
    st: &State,
    d: DomainRow,
    min_age: i64,
    by_owner: bool,
) -> ApiResult<Option<DomainRow>> {
    let fresh = d
        .checked_at
        .as_deref()
        .and_then(age_secs)
        .is_some_and(|a| (0..min_age).contains(&a));
    let due = proof_due(&d);
    if fresh && !due {
        return Ok(Some(d));
    }
    let retry = by_owner && d.verified_at.is_some() && d.proof_misses > 0;
    let mut p = None;
    let mut proof = None;
    let mut moved = Moved::No;
    if d.verified_at.is_none() {
        if proven(st, &d).await == Some(true) {
            proof = Some(true);
            moved = free_if_moved(st, &d.host, &d.app, &d.workspace).await?;
        } else {
            p = Some(format!(
                "{} is not confirmed as yours yet. Add a TXT entry named {} with the value {}; a new entry can take up to an hour to show.",
                d.host,
                proof_name(&d.host),
                proof_value(st, &d.host, &d.workspace)
            ));
        }
    } else if due && claim_proof(st, &d)? {
        proof = proven(st, &d).await;
    } else if retry && !due {
        // out of turn: only a found proof counts (and then restarts the timer); a miss leaves the timer alone,
        // so pressing "check again" never puts off the due lookups that end a name whose proof is gone
        proof = proven(st, &d).await.filter(|&found| found);
    }
    let misses = match proof {
        Some(true) => 0,
        Some(false) => d.proof_misses + 1,
        None => d.proof_misses,
    };
    if d.verified_at.is_some() && misses > 0 {
        p = Some(format!(
            "{} no longer has its TXT entry {} with the value {}. Add it again and keep it: without it the name stops being this app's.",
            d.host,
            proof_name(&d.host),
            proof_value(st, &d.host, &d.workspace)
        ));
    }
    if p.is_none() {
        p = problem(&st.cfg.domain_ips, &d.host, &lookup(st, &d.host).await);
    }
    let c = st.db.lock().unwrap();
    let now = util::now();
    let same = |n: &DomainRow| n.host == d.host && n.workspace == d.workspace;
    // the stored count, not the one read before the lookups: another check may have counted meanwhile
    let stored = db::domain_of(&c, &d.app)?
        .filter(same)
        .map(|n| n.proof_misses);
    let gone = d.verified_at.is_some()
        && proof == Some(false)
        && stored.unwrap_or(d.proof_misses) + 1 >= PROOF_MISSES;
    if gone {
        let msg = format!(
            "{} is no longer this app's: its TXT entry {} was missing at several checks. Add it again with the value {}, then check again.",
            d.host,
            proof_name(&d.host),
            proof_value(st, &d.host, &d.workspace)
        );
        if db::drop_domain_verified(&c, &d, &now, &msg)? > 0 {
            tracing::warn!(host = %d.host, app = %d.app, workspace = %d.workspace,
                "own domain: proof gone, name no longer served");
        }
    } else {
        // in the same hold of the database as the write: a name is verified for one app only
        if p.is_none()
            && db::get_domain(&c, &d.host)?
                .is_some_and(|o| o.verified_at.is_some() && o.app != d.app)
        {
            p = Some(
                if moved == Moved::BothCodes {
                    TAKEN_BOTH
                } else {
                    TAKEN
                }
                .into(),
            );
        }
        db::set_domain_check(&c, &d, &now, p.as_deref(), proof)?;
    }
    Ok(db::domain_of(&c, &d.app)?.filter(same))
}

/// For the hourly sweep: looks the proof of every verified name up again when it is due (ORCH-3687), so a
/// name that lapsed or changed hands stops serving the old app even when nobody asks for it.
pub async fn recheck_proofs(st: &State) {
    if !enabled(st) {
        return;
    }
    let rows = db::verified_domains(&st.db.lock().unwrap());
    let due: Vec<DomainRow> = db::read_or_log("the own domains", rows)
        .unwrap_or_default()
        .into_iter()
        .filter(proof_due)
        .collect();
    for d in due {
        let host = d.host.clone();
        if let Err(e) = check(st, d, 0, false).await {
            tracing::warn!(host = %host, "own domain proof re-check failed: {}", e.message);
        }
    }
}

/// The DNS entries a person makes for the domain and keeps: the proof (looked up again now and then, ORCH-3687),
/// then the addresses.
fn records(st: &State, d: &DomainRow) -> Vec<Value> {
    let mut out = vec![
        json!({"type": "TXT", "name": proof_name(&d.host), "value": proof_value(st, &d.host, &d.workspace)}),
    ];
    for ip in &st.cfg.domain_ips {
        out.push(json!({"type": if ip.is_ipv4() { "A" } else { "AAAA" }, "name": d.host, "value": ip.to_string()}));
    }
    out
}

/// What an app's JSON says about its domain. `status`: `ready` (verified and its DNS points here) or
/// `waiting`, then `problem` says what to do and `records` what to enter.
pub fn json(st: &State, d: &DomainRow) -> Value {
    let ready = d.verified_at.is_some() && d.problem.is_none();
    json!({
        "records": records(st, d),
        "host": d.host,
        "url": format!("https://{}", d.host),
        "status": if ready { "ready" } else { "waiting" },
        "problem": d.problem,
        "added_at": d.added_at,
        "checked_at": d.checked_at,
    })
}

const NOT_PUBLIC: &str = "This app is on the private network now, so nothing answers on its own domain. Change its reach to public and the domain works again, or remove the domain.";

/// The app's domain for `apps::app_json`; None when the app has none or own domains are off. An app that is
/// no longer on the internet (its reach was changed after the domain was set) keeps the name stored, but it is
/// not `ready`: nothing answers on it (`apps::serve_host`, `ask`), and `problem` says so.
pub fn of_app(st: &State, app: &db::AppRow) -> Option<Value> {
    if !enabled(st) {
        return None;
    }
    let d = db::domain_of(&st.db.lock().unwrap(), &app.name)
        .ok()
        .flatten()
        .filter(|d| d.workspace == app.workspace)?;
    let mut v = json(st, &d);
    if app.reach != "public" {
        v["status"] = "waiting".into();
        v["problem"] = NOT_PUBLIC.into();
    }
    Some(v)
}

/// For `/v1/whoami`: where a domain's DNS must point (the proof entry comes with the domain, once it is set).
/// Null when own domains are off.
pub fn guide(st: &State) -> Value {
    if !enabled(st) {
        return Value::Null;
    }
    let records: Vec<Value> = st
        .cfg
        .domain_ips
        .iter()
        .map(|ip| json!({"type": if ip.is_ipv4() { "A" } else { "AAAA" }, "value": ip.to_string()}))
        .collect();
    json!({"records": records, "cname": st.cfg.public_host()})
}

fn app_of(st: &State, w: &Workspace, app: &str) -> ApiResult<db::AppRow> {
    match db::get_app(&st.db.lock().unwrap(), app)? {
        Some(a) if a.workspace == w.id => Ok(a),
        _ => Err(ApiError::not_found("No such app.")),
    }
}

fn answer(st: &State, app: &str) -> ApiResult<Value> {
    let a = db::get_app(&st.db.lock().unwrap(), app)?
        .ok_or_else(|| ApiError::not_found("No such app."))?;
    Ok(crate::apps::app_json(st, &a))
}

/// Stores `raw` as the app's domain (in place of the one it had) and checks its DNS at once.
pub async fn set(st: &State, w: &Workspace, app: &str, raw: &str) -> ApiResult<Value> {
    if !enabled(st) {
        return Err(off());
    }
    let host = valid(st, raw)?;
    // another app holds the name: it loses it when the proof entry now holds this workspace's code and not its
    // own (the name changed hands). One TXT lookup, counted like a new name.
    let held = {
        let c = st.db.lock().unwrap();
        db::get_app(&c, app)?.is_some_and(|a| a.workspace == w.id)
            && db::get_domain(&c, &host)?.is_some_and(|d| d.verified_at.is_some() && d.app != app)
    };
    if held {
        count_new_name(st, &w.id)?;
        if free_if_moved(st, &host, app, &w.id).await? == Moved::BothCodes {
            return Err(ApiError::conflict(TAKEN_BOTH));
        }
    }
    let row = {
        // one hold of the database: who owns the app and who holds the name cannot change in between
        let c = st.db.lock().unwrap();
        let a = db::get_app(&c, app)?
            .filter(|a| a.workspace == w.id)
            .ok_or_else(|| ApiError::not_found("No such app."))?;
        if a.reach != "public" {
            return Err(ApiError::invalid(
                "Only an app with reach public can have its own domain. Change its reach first.",
            ));
        }
        if st.cfg.host_of(&a.name, &a.workspace).is_some() {
            return Err(ApiError::conflict(
                "The operator already gave this app a host name of its own. Ask them to change it.",
            ));
        }
        if db::get_domain(&c, &host)?.is_some_and(|d| d.verified_at.is_some() && d.app != a.name) {
            return Err(ApiError::conflict(TAKEN));
        }
        match db::domain_of(&c, &a.name)? {
            // the same name again: a look at its DNS, no more often than "check again"
            Some(d) if d.host == host && d.workspace == w.id => (d, RECHECK_SECS),
            _ => {
                count_new_name(st, &w.id)?;
                db::put_domain(&c, &host, &a.name, &w.id, &util::now())?;
                tracing::info!(app = %a.name, workspace = %w.id, host = %host, "own domain set");
                let d = db::domain_of(&c, &a.name)?
                    .ok_or_else(|| ApiError::internal("domain not stored"))?;
                (d, 0)
            }
        }
    };
    check(st, row.0, row.1, true).await?;
    answer(st, app)
}

/// Looks the app's domain up again (after the person changed their DNS).
pub async fn recheck(st: &State, w: &Workspace, app: &str) -> ApiResult<Value> {
    if !enabled(st) {
        return Err(off());
    }
    let a = app_of(st, w, app)?;
    let row = db::domain_of(&st.db.lock().unwrap(), &a.name)?
        .filter(|d| d.workspace == w.id)
        .ok_or_else(|| ApiError::not_found("This app has no own domain. Add one first."))?;
    check(st, row, RECHECK_SECS, true).await?;
    answer(st, app)
}

/// Takes the app's domain away; the name answers nothing from then on. Fine when there was none.
pub fn remove(st: &State, w: &Workspace, app: &str) -> ApiResult<()> {
    let c = st.db.lock().unwrap();
    db::get_app(&c, app)?
        .filter(|a| a.workspace == w.id)
        .ok_or_else(|| ApiError::not_found("No such app."))?;
    if db::delete_domain_of(&c, app)? > 0 {
        tracing::info!(app = %app, workspace = %w.id, "own domain removed");
    }
    Ok(())
}

/// The operator takes an app's domain away (a name taken by the wrong workspace). True when there was one.
pub fn admin_remove(st: &State, app: &str) -> ApiResult<bool> {
    let n = db::delete_domain_of(&st.db.lock().unwrap(), app)?;
    if n > 0 {
        tracing::info!(app = %app, "own domain removed (admin)");
    }
    Ok(n > 0)
}

/// Where a request goes by its Host.
pub enum Route {
    /// The publish server itself answers: its own name, or no name at all (no Host, an address, `localhost`).
    Publish,
    /// A verified domain: only its app answers.
    App(AppHost),
    /// Any other name: nothing answers. A domain that waits, one that was removed (the proxy may still hold
    /// its TLS cert) and a name nobody stored never show the publish site under a foreign name.
    Closed,
}

/// With own domains on, the publish server answers only under its own name; every other name is an app's
/// verified domain or nothing. Only the Host of the request counts (never a forwarded-host header), compared
/// whole, in lower case, without port and trailing dot. Whether the app still exists, belongs to that workspace and has reach
/// public is checked again by `apps::serve_host` on every request.
pub fn route(st: &State, host_header: &str) -> Route {
    if !enabled(st) {
        return Route::Publish;
    }
    let (h, _) = split_authority(host_header, 443);
    let is_address = h
        .trim_start_matches('[')
        .trim_end_matches(']')
        .parse::<IpAddr>()
        .is_ok();
    // one plain label (`localhost`, a name on the private network) can never be an own domain
    let label = h.strip_suffix('.').unwrap_or(&h);
    let one_label = !label.contains('.') && host_name(&format!("{label}.x")).is_some();
    // no Host at all; a Host such as `:443` that is empty only once its port is gone fails closed below
    if host_header.is_empty() || is_address || one_label {
        return Route::Publish;
    }
    // a name the check refuses (a bad port, `_`, an empty label, anything odd) fails closed, never the publish site
    let Some(host) = host_name(&h) else {
        return Route::Closed;
    };
    if host == st.cfg.public_host() {
        return Route::Publish;
    }
    match db::get_domain(&st.db.lock().unwrap(), &host) {
        Ok(Some(d)) if d.verified_at.is_some() && !reserved(st, &host) => Route::App(AppHost {
            host: d.host,
            app: d.app,
            workspace: d.workspace,
        }),
        // also on a database error: never the publish site on another name
        _ => Route::Closed,
    }
}

/// True when the request came straight from a program on this machine: the connection is from loopback, the
/// Host is a loopback address and no proxy passed it on. The proxy in front adds `X-Forwarded-For` to every
/// request it forwards, and a visitor cannot take that header away.
fn from_this_machine(req: &Request) -> bool {
    let peer = req
        .extensions()
        .get::<ConnectInfo<SocketAddr>>()
        .is_some_and(|c| c.0.ip().to_canonical().is_loopback());
    let h = req.headers();
    let host = h
        .get(header::HOST)
        .and_then(|v| v.to_str().ok())
        .map(|v| split_authority(v, 80).0)
        .unwrap_or_default();
    let host_ok = host == "localhost"
        || host
            .trim_start_matches('[')
            .trim_end_matches(']')
            .parse::<IpAddr>()
            .is_ok_and(|ip| ip.is_loopback());
    let forwarded = ["x-forwarded-for", "x-forwarded-host", "forwarded", "via"]
        .iter()
        .any(|k| h.contains_key(*k));
    peer && host_ok && !forwarded
}

#[derive(serde::Deserialize)]
pub struct AskQ {
    domain: Option<String>,
}

fn no() -> Response {
    (StatusCode::NOT_FOUND, "no\n").into_response()
}

/// `GET /_/ask-domain?domain=<name>`: the question the proxy asks before it gets https for a name it has no
/// site for. `200` only when the name is a verified domain of an app that exists, still belongs to the
/// workspace that set it, has reach public and has not expired, and the name's DNS points at this server now.
/// Every other case is the same `404`, also for a caller that is not on this machine. Only a verified name
/// costs a DNS lookup, at most one a minute.
pub async fn ask(St(st): St<State>, Query(q): Query<AskQ>, req: Request) -> Response {
    if !enabled(&st) || !from_this_machine(&req) {
        return no();
    }
    let Some(host) = q.domain.as_deref().and_then(host_name) else {
        return no();
    };
    if reserved(&st, &host) {
        return no();
    }
    let row = {
        let c = st.db.lock().unwrap();
        let Some(d) = db::get_domain(&c, &host)
            .ok()
            .flatten()
            .filter(|d| d.verified_at.is_some())
        else {
            return no();
        };
        let now = util::now();
        let live = db::get_app(&c, &d.app).ok().flatten().is_some_and(|a| {
            a.workspace == d.workspace
                && a.reach == "public"
                && a.expires_at.as_deref().is_none_or(|e| e > now.as_str())
        });
        if !live {
            return no();
        }
        d
    };
    match check(&st, row, ASK_SECS, false).await {
        Ok(Some(d)) if d.verified_at.is_some() && d.problem.is_none() => {
            tracing::info!(host = %host, app = %d.app, "own domain: https allowed");
            (StatusCode::OK, "ok\n").into_response()
        }
        _ => {
            tracing::info!(host = %host, "own domain: https refused, its DNS does not point here");
            no()
        }
    }
}
