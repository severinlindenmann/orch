//! The web app (ORCH-4140, proposal of ORCH-4137 sections 2, 3, 4, 6 and 8): a person signs in at `/app` with their
//! relay account; each browser becomes a device of kind `web` tied to that person from its first second.
//!
//! - Reach of a web device = the workspaces the person has a right on AND whose Web app switch a relay admin turned
//!   on AND that did not turn it off for themselves (the workspace's veto). It is computed from those three on every
//!   call (`reach_of`); `phones.workspaces` holds a copy that `sync` rewrites after every change of a switch, a
//!   veto or a right, so the paths that fan out to devices see the same list.
//! - Old browser links (kind `browser`, ORCH-1197) obey the switch and the veto too (and the person's rights once
//!   tied): their grant stays in `phones.grant_ws`. They stop at `old_links_end` (7 days after this build first ran,
//!   or at once by the admin's "Stop all old browser links now").
//! - Session: the `__Host-orch_app` cookie (Secure, HttpOnly, SameSite=Strict, Path=/), only its hash stored. It is
//!   honoured only on the app and device routes of the public listener (`session_layer`), only with the
//!   `X-Orch-App: 1` header, `Sec-Fetch-Site: same-origin` and the exact `Origin` when the browser sends them.
//!   The admin listener never reads it.
//! - Writes of a web device carry a proof made with the browser's own Ed25519 key (`X-Orch-Proof`), checked here.
//! - Step-up: Always, a command approval and Merge / Put it live need an authenticator code from the last 10 min.
use crate::api::parse_body;
use crate::error::*;
use crate::signin as si;
use crate::state::AppState;
use crate::store;
use crate::util::*;
use axum::body::{Body, Bytes};
use axum::extract::{ConnectInfo, State};
use axum::http::{header, HeaderMap, HeaderValue, Method, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
use base64::Engine;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use sha2::Sha256;
use std::net::SocketAddr;

pub const SESSION_COOKIE: &str = "__Host-orch_app";
pub const FLOW_COOKIE: &str = "__Host-orch_app_flow";
/// One-click continue (ORCH-4249): a second cookie of a web session, readable only on the relay's sign-in pages
/// (`Path=/signin`) and sent on a link from a dashboard (`SameSite=Lax`; the session cookie stays Strict). It
/// works while its session lives and an authenticator code was typed in this browser in the last `CONTINUE_SECS`.
pub const CONT_COOKIE: &str = "__Secure-orch_cont";
pub const CONTINUE_SECS: i64 = 7 * 86400;
/// `signin_flows.workspace` of a relay-own flow (the web app signs in to the relay, not to a workspace).
pub const APP_FLOW: &str = "relay:app";
/// A session lives at most this long, and ends after this long unused (then a fresh sign-in with the code).
pub const SESSION_MAX: i64 = 30 * 86400;
pub const SESSION_IDLE: i64 = 14 * 86400;
/// A shared computer: the session ends after this long, whatever happens.
pub const SHARED_MAX: i64 = 12 * 3600;
/// An authenticator code is fresh this long (step-up, re-key).
pub const STEP_UP_SECS: i64 = 600;
/// Old browser links keep working this long after this build first ran.
pub const OLD_LINK_GRACE: i64 = 7 * 86400;
/// A write's proof may be this old (or this far ahead).
pub const PROOF_SKEW: i64 = 300;
/// How long a used proof is remembered: longer than any such proof is taken (`PROOF_SKEW` on both sides).
const SIG_KEEP: i64 = 2 * PROOF_SKEW + 60;
/// A text written offline waits in the browser's outbox with its proof made when it was written (ORCH-4142): the
/// relay takes it up to this long after (once: the relay dedupes on its `client_id`), never older.
pub const QUEUED_MAX: i64 = 24 * 3600;
/// The one write that may wait in the outbox.
pub const QUEUED_PATH: &str = "/v1/phone/send";
/// Sign-in starts per client address in `START_WINDOW` (ORCH-3867 F2), and open app flows in all
/// (a full list drops one, `signin::make_room`).
pub const STARTS_PER_ADDR: i64 = 20;
pub const START_WINDOW: i64 = 600;
pub const APP_FLOWS_OPEN: i64 = 500;
/// The internal header `session_layer` sets for a signed-in browser; any copy a client sends is dropped first.
pub const DEVICE_HEADER: &str = "x-orch-web-device";

pub const STEP_UP_LINE: &str =
    "This needs a fresh code from your authenticator app. Type it, then try again.";
const SETTING_END: &str = "old_browser_links_end";

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    for col in [
        "web_app INTEGER NOT NULL DEFAULT 0",
        "web_app_by TEXT",
        "web_app_at INTEGER",
        "web_app_veto INTEGER NOT NULL DEFAULT 0",
        "web_app_veto_at INTEGER",
    ] {
        crate::store::add_column(c, "workspaces", col)?;
    }
    crate::store::add_column(c, "phones", "grant_ws TEXT")?;
    // ORCH-4142: the browser's notification address (Web Push), sealed with the master key
    crate::store::add_column(c, "phones", "web_push TEXT")?;
    crate::store::add_column(c, "signin_flows", "app_bind TEXT")?;
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS web_sigs(hash TEXT PRIMARY KEY, at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS web_sessions(hash TEXT PRIMARY KEY, device TEXT NOT NULL, person TEXT NOT NULL,
            gen INTEGER NOT NULL, shared INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
            last_used INTEGER NOT NULL, stepup_at INTEGER);
        CREATE INDEX IF NOT EXISTS web_sessions_dev ON web_sessions(device);
        CREATE TABLE IF NOT EXISTS relay_history(seq INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL,
            kind TEXT NOT NULL, who TEXT NOT NULL, what TEXT NOT NULL);",
    )?;
    // ORCH-4940: every phone and web app browser a person had, also after it ended: what a new browser of theirs reads.
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS person_devices(device TEXT PRIMARY KEY, person TEXT NOT NULL,
            since INTEGER NOT NULL, ended_at INTEGER);
        CREATE INDEX IF NOT EXISTS person_devices_person ON person_devices(person);
        INSERT OR IGNORE INTO person_devices(device,person,since)
            SELECT id, person_id, COALESCE(paired_at, created_at) FROM phones
            WHERE kind IN ('web','phone') AND person_id IS NOT NULL AND token_hash IS NOT NULL;",
    )?;
    // ORCH-4249: the continue cookie's hash (only on a session that is not on a shared computer)
    crate::store::add_column(c, "web_sessions", "cont_hash TEXT")?;
    c.execute(
        "CREATE INDEX IF NOT EXISTS web_sessions_cont ON web_sessions(cont_hash)",
        [],
    )?;
    // Old browser links: what the admin gave them stays as their grant; their reach is cut down from it.
    c.execute(
        "UPDATE phones SET grant_ws=workspaces WHERE kind='browser' AND grant_ws IS NULL",
        [],
    )?;
    c.execute(
        "INSERT OR IGNORE INTO settings(k,v) VALUES(?1,?2)",
        params![
            SETTING_END,
            (now() + OLD_LINK_GRACE).to_string().into_bytes()
        ],
    )?;
    Ok(())
}

// ---------- history ----------

/// One line in the relay's history (audit): the switch, a veto, a web sign-in, a new key, a sign-out, a cut.
pub fn history(c: &Connection, kind: &str, who: &str, what: &str) {
    let _ = c.execute(
        "INSERT INTO relay_history(at,kind,who,what) VALUES(?1,?2,?3,?4)",
        params![now(), kind, who, what],
    );
    let _ = c.execute(
        "DELETE FROM relay_history WHERE seq <= (SELECT MAX(seq) FROM relay_history) - 5000",
        [],
    );
}

pub fn history_json(c: &Connection, limit: i64) -> rusqlite::Result<Value> {
    let mut st =
        c.prepare("SELECT at,kind,who,what FROM relay_history ORDER BY seq DESC LIMIT ?1")?;
    let items: Vec<Value> = st
        .query_map([limit], |r| {
            Ok(
                json!({"at": fmt_time(r.get(0)?), "kind": r.get::<_, String>(1)?,
                "who": r.get::<_, String>(2)?, "what": r.get::<_, String>(3)?}),
            )
        })?
        .collect::<Result<_, _>>()?;
    Ok(json!({ "items": items }))
}

// ---------- what a device reads ----------

/// Which stored messages a device reads, next to its workspace list: broadcasts stored since `since`, and what was sent
/// to or by one of `ids`.
pub struct Reads {
    pub since: i64,
    pub ids: Vec<String>,
}

impl Reads {
    pub fn ids_json(&self) -> String {
        serde_json::to_string(&self.ids).unwrap_or("[]".into())
    }
}

/// A phone reads what came after it paired, and its own texts. A web app browser reads what any phone or browser of the
/// same person could read (ORCH-4940, owner 22 Dec): signing in again does not empty the chats. The workspace list
/// (`reach_of`) is not touched by this: it is the person's rights as they are now.
pub fn reads(c: &Connection, pid: &str) -> rusqlite::Result<Reads> {
    let (kind, person, since): (String, Option<String>, i64) = c.query_row(
        "SELECT kind, person_id, COALESCE(paired_at, created_at) FROM phones WHERE id=?1",
        [pid],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    let mut out = Reads {
        since,
        ids: vec![pid.to_string()],
    };
    if let (true, Some(person)) = (kind == "web", person) {
        let mut st =
            c.prepare_cached("SELECT device, since FROM person_devices WHERE person=?1")?;
        for row in st.query_map([person], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?))
        })? {
            let (dev, since) = row?;
            out.since = out.since.min(since);
            if dev != pid {
                out.ids.push(dev);
            }
        }
    }
    Ok(out)
}

/// Call when a phone is paired or a browser signed in. Paired again, the first time stays. A device never changes its
/// person (ORCH-4504).
pub fn remember_device(c: &Connection, pid: &str) -> rusqlite::Result<()> {
    c.execute(
        "INSERT OR IGNORE INTO person_devices(device,person,since)
         SELECT id, person_id, COALESCE(paired_at, created_at) FROM phones
         WHERE id=?1 AND kind IN ('web','phone') AND person_id IS NOT NULL",
        [pid],
    )?;
    Ok(())
}

// ---------- reach ----------

/// The workspaces a person may open in the web app: a right, the switch on, no veto. Sorted by name.
pub fn web_reach(c: &Connection, person: &str) -> rusqlite::Result<Vec<String>> {
    if !devices_on(c, person)? {
        return Ok(vec![]);
    }
    let mut st = c.prepare(
        "SELECT w.id FROM person_rights r JOIN workspaces w ON w.id=r.workspace
         WHERE r.person=?1 AND w.web_app=1 AND w.web_app_veto=0 ORDER BY w.name COLLATE NOCASE, w.id",
    )?;
    let out = st
        .query_map([person], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    Ok(out)
}

/// The person's "Phones and browsers" switch (ORCH-4504, on by default). A person that is gone counts as off.
pub fn devices_on(c: &Connection, person: &str) -> rusqlite::Result<bool> {
    Ok(
        c.query_row("SELECT devices<>0 FROM people WHERE id=?1", [person], |r| {
            r.get::<_, bool>(0)
        })
        .optional()?
        .unwrap_or(false),
    )
}

/// The workspaces a person's phones reach (ORCH-4504): every right of the person while their switch is on. The
/// workspace's Web app switch and veto are for browsers only. Sorted by name.
pub fn phone_reach(c: &Connection, person: &str) -> rusqlite::Result<Vec<String>> {
    if !devices_on(c, person)? {
        return Ok(vec![]);
    }
    let mut st = c.prepare(
        "SELECT w.id FROM person_rights r JOIN workspaces w ON w.id=r.workspace
         WHERE r.person=?1 ORDER BY w.name COLLATE NOCASE, w.id",
    )?;
    let out = st
        .query_map([person], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    Ok(out)
}

/// Is the web app on for this workspace (switch on, no veto)?
pub fn web_app_open(c: &Connection, ws: &str) -> bool {
    c.query_row(
        "SELECT web_app=1 AND web_app_veto=0 FROM workspaces WHERE id=?1",
        [ws],
        |r| r.get::<_, bool>(0),
    )
    .optional()
    .ok()
    .flatten()
    .unwrap_or(false)
}

/// The reach of a device as it is now. Every phone belongs to a person (ORCH-4504); one without reaches nothing
/// (the relay removes such phones at start, `drop_phones_without_person`).
pub fn reach_of(c: &Connection, pid: &str) -> rusqlite::Result<Option<Vec<String>>> {
    let Some(mut list) = reach_raw(c, pid)? else {
        return Ok(None);
    };
    // ORCH-4504: what the device dropped, or what dropped it, stays off
    let dropped: Vec<String> = c
        .prepare("SELECT ws FROM phone_drops WHERE phone=?1")?
        .query_map([pid], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    list.retain(|w| !dropped.contains(w));
    Ok(Some(list))
}

fn reach_raw(c: &Connection, pid: &str) -> rusqlite::Result<Option<Vec<String>>> {
    let row: Option<(String, Option<String>, Option<String>)> = c
        .query_row(
            "SELECT kind, person_id, grant_ws FROM phones WHERE id=?1",
            [pid],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()?;
    let Some((kind, person, grant)) = row else {
        return Ok(Some(vec![]));
    };
    match kind.as_str() {
        // a Mac reaches no chat feed (ORCH-4450): its reach is the Mac rules in mac.rs, never this list
        "computer" => Ok(Some(vec![])),
        "web" => match person {
            Some(p) => web_reach(c, &p).map(Some),
            None => Ok(Some(vec![])),
        },
        "browser" => {
            if old_links_ended(c) {
                return Ok(Some(vec![]));
            }
            // ORCH-4504: an old link tied to a person also stops when the person's switch is off
            if let Some(p) = person.as_deref() {
                if !devices_on(c, p)? {
                    return Ok(Some(vec![]));
                }
            }
            let mut out = vec![];
            for w in store::parse_ws_list(grant.as_deref().unwrap_or("[]")) {
                let right = match person.as_deref() {
                    Some(p) => si::right_of(c, p, &w)?.is_some(),
                    None => true,
                };
                if right && web_app_open(c, &w) {
                    out.push(w);
                }
            }
            Ok(Some(out))
        }
        _ => match person {
            Some(p) => phone_reach(c, &p).map(Some),
            None => Ok(Some(vec![])),
        },
    }
}

/// ORCH-4504 (owner 18 Dec: no old path): a phone paired before phones belonged to a person is removed once at
/// relay start; it is paired again with a new phone code for its person. Its workspaces get the hint.
pub fn drop_phones_without_person(
    c: &Connection,
    key: &crate::crypto::Key,
) -> rusqlite::Result<()> {
    let ids: Vec<(String, String)> = c
        .prepare("SELECT id, name FROM phones WHERE kind='phone' AND person_id IS NULL")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<Result<_, _>>()?;
    let mut touched: Vec<String> = vec![];
    for (id, name) in ids {
        crate::idle::remember_removed(c, &id, "admin", None);
        touched.extend(crate::idle::remove_phone(c, &id)?);
        history(
            c,
            "phone_removed",
            &name,
            &format!(
                "{name} removed: it belonged to no person. Make a new phone code for its person."
            ),
        );
    }
    touched.sort();
    touched.dedup();
    if !touched.is_empty() {
        store::bump_and_hint(c, key, &touched)?;
    }
    Ok(())
}

/// Rewrite the stored list of every web device, old browser link and phone from `reach_of`; the workspaces whose device
/// list changed get a hint (as after a pairing). Call after a switch, a veto, a right or a person changed.
pub fn sync(c: &Connection, key: &crate::crypto::Key) -> rusqlite::Result<()> {
    type Row = (String, String, String, String, bool);
    let ids: Vec<Row> = c
        .prepare("SELECT id, workspaces, kind, name, token_hash IS NOT NULL FROM phones")?
        .query_map([], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
        })?
        .collect::<Result<_, _>>()?;
    let mut changed: Vec<String> = vec![];
    for (id, stored, kind, dname, set_up) in ids {
        let Some(now_list) = reach_of(c, &id)? else {
            continue;
        };
        let old = store::parse_ws_list(&stored);
        if old != now_list {
            c.execute(
                "UPDATE phones SET workspaces=?2 WHERE id=?1",
                params![id, serde_json::to_string(&now_list).unwrap()],
            )?;
            if kind != "web" && kind != "browser" {
                // a phone that lost a workspace forgets its mutes there (as the admin's edit did)
                for w in old.iter().filter(|w| !now_list.contains(w)) {
                    store::forget_group_mutes_of(c, &id, w);
                    // a mute of a workspace it lost does not come back with a new right
                    c.execute(
                        "DELETE FROM phone_mutes WHERE phone=?1 AND ws=?2",
                        params![id, w],
                    )?;
                }
                // a code not scanned yet is no phone yet: no history line for it
                if set_up {
                    history(
                        c,
                        "phone_reach",
                        &dname,
                        &format!(
                            "{dname} now reaches {} workspace{} (was {})",
                            now_list.len(),
                            if now_list.len() == 1 { "" } else { "s" },
                            old.len()
                        ),
                    );
                }
            }
            for w in old.iter().chain(now_list.iter()) {
                if !(old.contains(w) && now_list.contains(w)) && !changed.contains(w) {
                    changed.push(w.clone());
                }
            }
        }
    }
    if !changed.is_empty() {
        store::bump_and_hint(c, key, &changed)?;
    }
    Ok(())
}

// ---------- the switch and the veto ----------

/// `on` is the admin's switch; the workspace's own off is `off_here` (relay-api.md). `workspace_off` is its older
/// name, which the admin page reads. The routes add the `url` (`admin::web_app_url`).
pub fn switch_json(c: &Connection, ws: &str) -> Value {
    c.query_row(
        "SELECT web_app, web_app_by, web_app_at, web_app_veto, web_app_veto_at FROM workspaces WHERE id=?1",
        [ws],
        |r| {
            let on: bool = r.get::<_, i64>(0)? == 1;
            let at: Option<i64> = r.get(2)?;
            let veto: bool = r.get::<_, i64>(3)? == 1;
            let vat: Option<i64> = r.get(4)?;
            Ok(json!({"on": on, "by": r.get::<_, Option<String>>(1)?, "at": at.map(fmt_time),
                "off_here": veto, "workspace_off": veto, "workspace_off_at": vat.map(fmt_time)}))
        },
    )
    .unwrap_or(json!({"on": false, "off_here": false, "workspace_off": false}))
}

/// The admin turns the Web app on or off for a workspace.
pub fn set_switch(
    c: &Connection,
    key: &crate::crypto::Key,
    ws: &str,
    on: bool,
    by: &str,
) -> Res<Value> {
    if !store::ws_exists(c, ws) {
        return Err(not_found("No such workspace."));
    }
    c.execute(
        "UPDATE workspaces SET web_app=?2, web_app_by=?3, web_app_at=?4 WHERE id=?1",
        params![ws, on as i64, by, now()],
    )?;
    let name = store::ws_name(c, ws).unwrap_or_default();
    history(
        c,
        "web_app",
        by,
        &format!(
            "Web app turned {} for {name}",
            if on { "on" } else { "off" }
        ),
    );
    sync(c, key)?;
    // the workspace learns it on its next refresh (whoami carries `web_app`)
    store::bump_and_hint(c, key, &[ws.to_string()])?;
    Ok(switch_json(c, ws))
}

/// The workspace turns the web app off (or back on) for itself. Wins over the admin's switch.
pub fn set_veto(c: &Connection, key: &crate::crypto::Key, ws: &str, off: bool) -> Res<Value> {
    c.execute(
        "UPDATE workspaces SET web_app_veto=?2, web_app_veto_at=?3 WHERE id=?1",
        params![ws, off as i64, now()],
    )?;
    let name = store::ws_name(c, ws).unwrap_or_default();
    history(
        c,
        "web_app_workspace",
        &name,
        &format!(
            "{name} turned the web app {} for itself",
            if off { "off" } else { "back on" }
        ),
    );
    sync(c, key)?;
    Ok(switch_json(c, ws))
}

// ---------- old browser links ----------

pub fn old_links_end(c: &Connection) -> i64 {
    c.query_row("SELECT v FROM settings WHERE k=?1", [SETTING_END], |r| {
        r.get::<_, Vec<u8>>(0)
    })
    .ok()
    .and_then(|v| String::from_utf8(v).ok())
    .and_then(|s| s.parse().ok())
    .unwrap_or(0)
}

pub fn old_links_ended(c: &Connection) -> bool {
    now() >= old_links_end(c)
}

/// How many old browser links are still there (signed in or waiting for their first use).
pub fn old_links_count(c: &Connection) -> i64 {
    c.query_row(
        "SELECT COUNT(*) FROM phones WHERE kind='browser'",
        [],
        |r| r.get(0),
    )
    .unwrap_or(0)
}

/// Remove every old browser link (at the end of the grace time, or now by the admin). Returns how many.
pub fn cut_old_links(c: &Connection, key: &crate::crypto::Key, by: &str) -> rusqlite::Result<i64> {
    let ids: Vec<String> = c
        .prepare("SELECT id FROM phones WHERE kind='browser'")?
        .query_map([], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    let mut hint: Vec<String> = vec![];
    for id in &ids {
        crate::idle::remember_removed(c, id, "old_link", None);
        for w in crate::idle::remove_phone(c, id)? {
            if !hint.contains(&w) {
                hint.push(w);
            }
        }
    }
    if !hint.is_empty() {
        store::bump_and_hint(c, key, &hint)?;
    }
    if !ids.is_empty() {
        history(
            c,
            "old_links",
            by,
            &format!(
                "{} old browser link{} stopped",
                ids.len(),
                if ids.len() == 1 { "" } else { "s" }
            ),
        );
    }
    Ok(ids.len() as i64)
}

/// The admin's "Stop all old browser links now".
pub fn stop_old_links_now(c: &Connection, key: &crate::crypto::Key) -> rusqlite::Result<i64> {
    c.execute(
        "INSERT OR REPLACE INTO settings(k,v) VALUES(?1,?2)",
        params![SETTING_END, now().to_string().into_bytes()],
    )?;
    cut_old_links(c, key, "admin")
}

/// From the idle sweep: once the grace time is over, the old links go; web sessions that ended are dropped,
/// and so are web devices without a session.
pub fn sweep(c: &Connection, key: &crate::crypto::Key) {
    if old_links_ended(c) && old_links_count(c) > 0 {
        let _ = cut_old_links(c, key, "relay");
    }
    let t = now();
    let _ = c.execute(
        "DELETE FROM web_sessions WHERE created_at < ?1 OR last_used < ?2 OR (shared=1 AND created_at < ?3)",
        params![t - SESSION_MAX, t - SESSION_IDLE, t - SHARED_MAX],
    );
    let gone: Vec<String> = c
        .prepare(
            "SELECT id FROM phones WHERE kind='web' AND NOT EXISTS(SELECT 1 FROM web_sessions s WHERE s.device=phones.id)",
        )
        .and_then(|mut st| {
            st.query_map([], |r| r.get(0))?
                .collect::<Result<Vec<String>, _>>()
        })
        .unwrap_or_default();
    let mut hint = vec![];
    for id in gone {
        if let Ok(old) = crate::idle::remove_phone(c, &id) {
            hint.extend(old);
        }
    }
    if !hint.is_empty() {
        hint.sort();
        hint.dedup();
        let _ = store::bump_and_hint(c, key, &hint);
    }
}

// ---------- the session ----------

fn cookie_named(h: &HeaderMap, name: &str) -> Option<String> {
    h.get_all(header::COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(';'))
        .find_map(|p| {
            p.trim()
                .strip_prefix(&format!("{name}="))
                .map(str::to_string)
        })
        .filter(|v| !v.is_empty())
}

fn hv<'a>(h: &'a HeaderMap, k: &str) -> Option<&'a str> {
    h.get(k).and_then(|v| v.to_str().ok())
}

/// The browser checks of every cookie call: the app's own header, and no other site.
pub fn browser_checks(public_url: &str, h: &HeaderMap) -> Res<()> {
    if hv(h, "x-orch-app") != Some("1") {
        return Err(forbidden("Use this from the orch web app."));
    }
    if let Some(s) = hv(h, "sec-fetch-site") {
        if s != "same-origin" {
            return Err(forbidden("Use this from the orch web app."));
        }
    }
    if let Some(o) = hv(h, "origin") {
        if o != public_url.trim_end_matches('/') {
            return Err(forbidden("Use this from the orch web app."));
        }
    }
    Ok(())
}

pub fn session_cookie(value: &str, shared: bool) -> String {
    let age = if shared {
        String::new()
    } else {
        format!("; Max-Age={SESSION_MAX}")
    };
    format!("{SESSION_COOKIE}={value}; Path=/; HttpOnly; Secure; SameSite=Strict{age}")
}

pub fn clear_cookie(name: &str) -> String {
    format!("{name}=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0")
}

/// The continue cookie (ORCH-4249), and the line that removes it.
pub fn continue_cookie(value: &str) -> String {
    format!("{CONT_COOKIE}={value}; Path=/signin; HttpOnly; Secure; SameSite=Lax; Max-Age={CONTINUE_SECS}")
}
pub fn clear_continue() -> String {
    format!("{CONT_COOKIE}=; Path=/signin; HttpOnly; Secure; SameSite=Lax; Max-Age=0")
}

/// Who may continue with one click on this browser (ORCH-4249): `(person, device)` of the web session whose
/// continue cookie this is, when that session is live, not on a shared computer, and an authenticator code was
/// typed in it in the last `CONTINUE_SECS`. Reads only; the sign-in pages call it.
pub fn continue_of(c: &Connection, h: &HeaderMap) -> rusqlite::Result<Option<(String, String)>> {
    let Some(v) = cookie_named(h, CONT_COOKIE) else {
        return Ok(None);
    };
    if v.is_empty() || v.len() > 100 {
        return Ok(None);
    }
    type Row = (
        String,
        String,
        i64,
        bool,
        i64,
        i64,
        Option<i64>,
        Option<i64>,
    );
    let row: Option<Row> = c
        .query_row(
            "SELECT s.device, s.person, s.gen, s.shared=1, s.created_at, s.last_used, s.stepup_at, p.gen
             FROM web_sessions s LEFT JOIN people p ON p.id=s.person WHERE s.cont_hash=?1",
            [token_hash(&v)],
            |r| {
                Ok((
                    r.get(0)?,
                    r.get(1)?,
                    r.get(2)?,
                    r.get(3)?,
                    r.get(4)?,
                    r.get(5)?,
                    r.get(6)?,
                    r.get(7)?,
                ))
            },
        )
        .optional()?;
    let Some((dev, person, gen, shared, created, used, code_at, pgen)) = row else {
        return Ok(None);
    };
    let t = now();
    let live = !shared
        && created + SESSION_MAX > t
        && used + SESSION_IDLE > t
        && pgen == Some(gen)
        && store::phone_exists(c, &dev)
        && devices_on(c, &person)?
        && code_at.is_some_and(|a| t - a <= CONTINUE_SECS);
    Ok(live.then_some((person, dev)))
}

/// device, person, gen, shared, created_at, last_used, the person's gen now
type SessionRow = (String, String, i64, bool, i64, i64, Option<i64>);

/// A live session: (device id, person, session hash). Ends it when its time, its person or the person's
/// generation (an admin Reset) is over, or their "Phones and browsers" switch is off (ORCH-4842).
pub fn session_of(c: &Connection, h: &HeaderMap) -> Res<Option<(String, String, String)>> {
    let Some(v) = cookie_named(h, SESSION_COOKIE) else {
        return Ok(None);
    };
    let hash = token_hash(&v);
    let row: Option<SessionRow> = c
        .query_row(
            "SELECT s.device, s.person, s.gen, s.shared=1, s.created_at, s.last_used, p.gen
             FROM web_sessions s LEFT JOIN people p ON p.id=s.person WHERE s.hash=?1",
            [&hash],
            |r| {
                Ok((
                    r.get(0)?,
                    r.get(1)?,
                    r.get(2)?,
                    r.get(3)?,
                    r.get(4)?,
                    r.get(5)?,
                    r.get(6)?,
                ))
            },
        )
        .optional()?;
    let Some((dev, person, gen, shared, created, used, pgen)) = row else {
        return Ok(None);
    };
    let t = now();
    let over = created + SESSION_MAX <= t
        || used + SESSION_IDLE <= t
        || (shared && created + SHARED_MAX <= t)
        || pgen != Some(gen)
        || !store::phone_exists(c, &dev)
        || !devices_on(c, &person)?;
    if over {
        end_device(c, &dev, None)?;
        return Ok(None);
    }
    if t - used >= 60 {
        c.execute(
            "UPDATE web_sessions SET last_used=?2 WHERE hash=?1",
            params![hash, t],
        )?;
    }
    Ok(Some((dev, person, hash)))
}

/// Sign a web device out: its sessions and its row go (the workspaces hear it on their next refresh).
pub fn end_device(
    c: &Connection,
    dev: &str,
    key: Option<&crate::crypto::Key>,
) -> rusqlite::Result<()> {
    c.execute("DELETE FROM web_sessions WHERE device=?1", [dev])?;
    let kind: Option<String> = c
        .query_row("SELECT kind FROM phones WHERE id=?1", [dev], |r| r.get(0))
        .optional()?;
    if kind.as_deref() == Some("web") {
        let old = crate::idle::remove_phone(c, dev)?;
        if let Some(k) = key {
            if !old.is_empty() {
                store::bump_and_hint(c, k, &old)?;
            }
        }
    }
    Ok(())
}

// ---------- the internal device header ----------

fn header_secret() -> &'static [u8; 32] {
    static S: std::sync::OnceLock<[u8; 32]> = std::sync::OnceLock::new();
    S.get_or_init(|| {
        let mut b = [0u8; 32];
        rand::RngCore::fill_bytes(&mut rand::thread_rng(), &mut b);
        b
    })
}

fn device_mac(id: &str) -> String {
    use hmac::{Hmac, Mac};
    let mut m = <Hmac<Sha256> as Mac>::new_from_slice(header_secret()).expect("hmac key");
    m.update(b"orch-web-device v1\n");
    m.update(id.as_bytes());
    B64URL.encode(m.finalize().into_bytes())
}

/// The device id `session_layer` vouched for on this request (`None` when it is not a web-app call).
pub fn vouched_device(h: &HeaderMap) -> Option<String> {
    let v = hv(h, DEVICE_HEADER)?;
    let (id, mac) = v.split_once('.')?;
    ct_eq(mac, &device_mac(id)).then(|| id.to_string())
}

// ---------- the write proof ----------

/// What the browser signs for a write: `orch-web-proof-v1`, method, path with query, SHA-256 of the body, time.
pub fn proof_text(method: &str, path_q: &str, body: &[u8], t: i64) -> String {
    format!(
        "orch-web-proof-v1\n{method}\n{path_q}\n{}\n{t}",
        sha256_hex(body)
    )
}

/// A text with a `client_id` to `QUEUED_PATH` (no query): the relay stores it once, however often it comes.
fn sent_once_anyway(method: &str, path_q: &str, body: &[u8]) -> bool {
    method == "POST"
        && path_q == QUEUED_PATH
        && serde_json::from_slice::<Value>(body)
            .ok()
            .is_some_and(|v| v["client_id"].as_str().is_some_and(|c| !c.is_empty()))
}

/// A text from the outbox: such a text, marked `X-Orch-Queued: 1`.
fn queued_text(h: &HeaderMap, method: &str, path_q: &str, body: &[u8]) -> bool {
    hv(h, "x-orch-queued") == Some("1") && sent_once_anyway(method, path_q, body)
}

fn check_proof(
    c: &Connection,
    dev: &str,
    h: &HeaderMap,
    method: &str,
    path_q: &str,
    body: &[u8],
) -> Res<()> {
    let key: Option<String> = c
        .query_row("SELECT sign_key FROM phones WHERE id=?1", [dev], |r| {
            r.get(0)
        })
        .optional()?
        .flatten();
    let Some(key) = key else {
        return Err(ApiError {
            status: StatusCode::FORBIDDEN,
            code: "key_needed",
            message: "This browser has no key yet, so it can only read. Reload the page; if it stays, use a newer browser.".into(),
        });
    };
    let bad = || ApiError {
        status: StatusCode::FORBIDDEN,
        code: "proof_needed",
        message: "This browser could not prove it is the one that signed in. Reload the page."
            .into(),
    };
    // `t.signature`, or `t.nonce.signature`: the nonce keeps two equal writes of one second apart
    let (t, rest) = hv(h, "x-orch-proof")
        .and_then(|p| p.split_once('.'))
        .ok_or_else(bad)?;
    let (nonce, sig) = match rest.split_once('.') {
        Some((n, s)) => (Some(n), s),
        None => (None, rest),
    };
    let t: i64 = t.parse().map_err(|_| bad())?;
    let oldest = if queued_text(h, method, path_q, body) {
        QUEUED_MAX
    } else {
        PROOF_SKEW
    };
    // the time is the client's number: any i64, so the age is counted without overflow (a far-off time is too old)
    let age = now().saturating_sub(t);
    if age < -PROOF_SKEW || age > oldest {
        return Err(if age > oldest && oldest == QUEUED_MAX {
            ApiError {
                status: StatusCode::FORBIDDEN,
                code: "queued_too_old",
                message: "This text waited more than a day to be sent, so the relay did not take it. Write it again."
                    .into(),
            }
        } else {
            bad()
        });
    }
    let raw = crate::signkeys::parse_public(&key).map_err(|_| bad())?;
    let vk = ed25519_dalek::VerifyingKey::from_bytes(&raw).map_err(|_| bad())?;
    let sig = B64URL.decode(sig).map_err(|_| bad())?;
    let sig = ed25519_dalek::Signature::from_slice(&sig).map_err(|_| bad())?;
    let mut text = proof_text(method, path_q, body, t);
    if let Some(n) = nonce {
        text = format!("{text}\n{n}");
    }
    vk.verify_strict(text.as_bytes(), &sig).map_err(|_| bad())?;
    // ORCH-4843: one proof, one write. Not for a text with its client id: the relay keeps one of those anyway, and
    // a queued one is sent again with the same proof after a lost answer.
    if sent_once_anyway(method, path_q, body) {
        return Ok(());
    }
    c.execute("DELETE FROM web_sigs WHERE at<?1", [now() - SIG_KEEP])?;
    let fresh = c.execute(
        "INSERT OR IGNORE INTO web_sigs(hash, at) VALUES(?1, ?2)",
        params![sha256_hex(&sig.to_bytes()), now()],
    )?;
    if fresh != 1 {
        return Err(ApiError {
            status: StatusCode::CONFLICT,
            code: "replayed",
            message: "This was already sent once.".into(),
        });
    }
    Ok(())
}

/// On the device and app routes of the public listener: drop any client copy of the internal header; for a call
/// with the session cookie (and no bearer token) check the browser, the session and, for a write, the proof; then
/// vouch for the device. A call with a bearer token (the phone app, an old browser link) passes unchanged.
pub async fn session_layer(
    State(app): State<AppState>,
    req: axum::extract::Request,
    next: axum::middleware::Next,
) -> Response {
    let (mut parts, body) = req.into_parts();
    parts.headers.remove(DEVICE_HEADER);
    let has_cookie = cookie_named(&parts.headers, SESSION_COOKIE).is_some();
    let path = parts.uri.path().to_string();
    // the sign-in routes read the cookie themselves; a bearer call is not a browser session
    if !has_cookie
        || parts.headers.contains_key(header::AUTHORIZATION)
        || path.starts_with("/app/signin/")
    {
        return next
            .run(axum::extract::Request::from_parts(parts, body))
            .await;
    }
    if let Err(e) = browser_checks(&app.cfg.public_url, &parts.headers) {
        return e.into_response();
    }
    // the session first: nobody without one makes the relay read a body (outside review, ORCH-4140)
    let dev = {
        let c = app.db.lock().unwrap();
        match session_of(&c, &parts.headers) {
            Ok(Some(s)) => s.0,
            Ok(None) => return signed_out(),
            Err(e) => return e.into_response(),
        }
    };
    let upload = parts.method == Method::POST && path == "/v1/phone/blobs";
    let max = match path.as_str() {
        _ if upload => crate::phone::MAX_PHONE_BLOB,
        "/v1/phone/transcribe" => crate::transcribe::MAX_AUDIO + 1024,
        _ => crate::api::MAX_JSON,
    };
    let too_large = || {
        ApiError {
            status: StatusCode::PAYLOAD_TOO_LARGE,
            code: "too_large",
            message: "This file is too big for the web app.".into(),
        }
        .into_response()
    };
    let write = !matches!(parts.method, Method::GET | Method::HEAD);
    // ORCH-4843: an upload takes its slot and day budget before its body is read; held until the answer
    let mut _hold = None;
    let (bytes, body) = if write && path.starts_with("/v1/") {
        let said = parts
            .headers
            .get(header::CONTENT_LENGTH)
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.parse::<usize>().ok());
        if said.is_some_and(|n| n > max) {
            return too_large();
        }
        if upload {
            match crate::phone::reserve_upload(&app, &dev, &parts.headers).await {
                Ok(h) => _hold = Some(h),
                Err(e) => return e.into_response(),
            }
            parts.extensions.insert(crate::phone::UploadReserved);
            match crate::phone::read_upload(&app, body).await {
                Ok(b) => (Some(Bytes::from(b)), None),
                Err(e) => return e.into_response(),
            }
        } else {
            match axum::body::to_bytes(body, max).await {
                Ok(b) => (Some(b), None),
                Err(_) => return too_large(),
            }
        }
    } else {
        (None, Some(body))
    };
    if let Some(b) = &bytes {
        let pq = parts
            .uri
            .path_and_query()
            .map(|p| p.as_str().to_string())
            .unwrap_or(path.clone());
        let c = app.db.lock().unwrap();
        if let Err(e) = check_proof(&c, &dev, &parts.headers, parts.method.as_str(), &pq, b) {
            return e.into_response();
        }
    }
    if let Ok(v) = HeaderValue::from_str(&format!("{dev}.{}", device_mac(&dev))) {
        parts.headers.insert(DEVICE_HEADER, v);
    }
    let body = match (bytes, body) {
        (Some(b), _) => Body::from(b),
        (None, Some(b)) => b,
        (None, None) => Body::empty(),
    };
    next.run(axum::extract::Request::from_parts(parts, body))
        .await
}

fn signed_out() -> Response {
    let mut r = ApiError {
        status: StatusCode::UNAUTHORIZED,
        code: "signed_out",
        message: "You are signed out. Sign in again.".into(),
    }
    .into_response();
    if let Ok(v) = HeaderValue::from_str(&clear_cookie(SESSION_COOKIE)) {
        r.headers_mut().append(header::SET_COOKIE, v);
    }
    r
}

// ---------- step-up ----------

/// Does a fresh authenticator code cover this device now?
pub fn stepped_up(c: &Connection, dev: &str) -> bool {
    c.query_row(
        "SELECT MAX(stepup_at) FROM web_sessions WHERE device=?1",
        [dev],
        |r| r.get::<_, Option<i64>>(0),
    )
    .ok()
    .flatten()
    .is_some_and(|t| now() - t <= STEP_UP_SECS)
}

pub fn step_up_needed() -> ApiError {
    ApiError {
        status: StatusCode::FORBIDDEN,
        code: "step_up_needed",
        message: STEP_UP_LINE.into(),
    }
}

pub fn is_web(c: &Connection, pid: &str) -> bool {
    c.query_row("SELECT kind='web' FROM phones WHERE id=?1", [pid], |r| {
        r.get::<_, bool>(0)
    })
    .unwrap_or(false)
}

/// Words of an option that puts something live: Merge, Put it live, Publish.
pub fn is_live_words(s: &str) -> bool {
    let w = s.trim().to_lowercase().replace(['_', '-'], " ");
    ["merge", "put it live", "put live", "publish", "go live"]
        .iter()
        .any(|k| w == *k || w.starts_with(&format!("{k} ")))
}

/// Does this device answer need a fresh code? Always (any scope), allowing a command card, and an answer whose
/// chosen option is Merge / Put it live.
pub fn answer_needs_step_up(item: &Value, msg: &Value) -> bool {
    let sub = msg["subtype"].as_str().unwrap_or("");
    if sub == "decision" {
        // fail closed (outside review): only a refusal, or Allow once on a card the relay knows is not a command,
        // goes without a fresh code
        let choice = msg["decision"]["choice"].as_str().unwrap_or("");
        return match choice {
            "deny" | "no" | "not_now" | "cancel" => false,
            "allow_once" => item.is_null() || item["kind"] == "command",
            _ => true,
        };
    }
    if sub == "answer" {
        let opt = msg["answer"]["option"].as_str().unwrap_or("");
        let words = [
            opt,
            msg["answer"]["label"].as_str().unwrap_or(""),
            msg["answer"]["text"].as_str().unwrap_or(""),
        ];
        if words.iter().any(|w| is_live_words(w) || risky_text(w)) {
            return true;
        }
        if let Some(opts) = item["request"]["options"].as_array() {
            return opts.iter().any(|o| {
                o["id"].as_str() == Some(opt)
                    && o["label"]
                        .as_str()
                        .is_some_and(|l| is_live_words(l) || risky_text(l))
            });
        }
    }
    false
}

// ---------- device name ----------

/// "Chrome on Windows" from the browser's User-Agent (only a label for the person and the admin).
pub fn device_name(h: &HeaderMap) -> String {
    let ua = hv(h, "user-agent").unwrap_or("");
    // Edge and Firefox name themselves differently on a phone (EdgiOS, EdgA, FxiOS) and carry Safari or Chrome too
    let browser = if ["Edg/", "EdgiOS/", "EdgA/"].iter().any(|k| ua.contains(*k)) {
        "Edge"
    } else if ua.contains("Firefox/") || ua.contains("FxiOS/") {
        "Firefox"
    } else if ua.contains("Chrome/") || ua.contains("CriOS/") {
        "Chrome"
    } else if ua.contains("Safari/") {
        "Safari"
    } else {
        "A browser"
    };
    let os = if ua.contains("iPhone") {
        "iPhone"
    } else if ua.contains("iPad") {
        "iPad"
    } else if ua.contains("Android") {
        "Android"
    } else if ua.contains("Windows") {
        "Windows"
    } else if ua.contains("Mac OS X") || ua.contains("Macintosh") {
        "Mac"
    } else if ua.contains("Linux") {
        "Linux"
    } else {
        ""
    };
    if os.is_empty() {
        browser.to_string()
    } else {
        format!("{browser} on {os}")
    }
}

// ---------- routes ----------

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/app/signin/start", post(start))
        .route("/app/signin/back", get(back))
        .route("/app/signin/finish", post(finish))
        .route("/app/me", get(me))
        .route("/app/key", post(register_key))
        .route("/app/stepup", post(step_up))
        .route("/app/signout", post(signout))
        .route("/app/signout-all", post(signout_all))
        .route("/app/shared", post(set_shared))
}

fn json_with_cookies(status: StatusCode, v: Value, cookies: &[String]) -> Response {
    let mut r = (status, Json(v)).into_response();
    let h = r.headers_mut();
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    for c in cookies {
        if let Ok(v) = HeaderValue::from_str(c) {
            h.append(header::SET_COOKIE, v);
        }
    }
    r
}

/// POST /app/signin/start `{state, code_challenge, code_challenge_method: "S256"}`: a relay-own flow. The browser
/// gets a binding cookie and the address of the relay's sign-in page. Limited per client address (ORCH-3867 F2).
async fn start(
    State(app): State<AppState>,
    peer: Option<ConnectInfo<SocketAddr>>,
    h: HeaderMap,
    body: Bytes,
) -> Res<Response> {
    browser_checks(&app.cfg.public_url, &h)?;
    let v = parse_body(&body)?;
    let tok = |k: &str, min: usize, max: usize| -> Option<String> {
        let s = v[k].as_str()?;
        (s.len() >= min
            && s.len() <= max
            && s.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_'))
        .then(|| s.to_string())
    };
    let state = tok("state", 22, 128)
        .ok_or_else(|| invalid("`state` must be 22 to 128 of A-Z, a-z, 0-9, - and _."))?;
    let challenge = tok("code_challenge", 43, 43)
        .ok_or_else(|| invalid("`code_challenge` must be 43 base64url characters."))?;
    if v["code_challenge_method"] != "S256" {
        return Err(invalid("`code_challenge_method` must be S256."));
    }
    let addr = crate::signin_pages::client_addr(peer.map(|p| p.0), &h);
    let c = app.db.lock().unwrap();
    let t = now();
    si::purge(&c, t);
    let k = format!("appstart:{}", si::addr_key(&addr));
    if si::failures(&c, &k, START_WINDOW) >= STARTS_PER_ADDR {
        return Err(limited(
            "Too many sign-ins started from this network. Wait a few minutes, then try again.",
        ));
    }
    si::fail(&c, &k);
    si::make_room(&c, APP_FLOW, APP_FLOWS_OPEN, t)?;
    let id = rand_id("sf_", 24);
    let bind = rand_token("", 32);
    let return_to = format!(
        "{}/app/signin/back",
        app.cfg.public_url.trim_end_matches('/')
    );
    c.execute(
        "INSERT INTO signin_flows(id,workspace,state,nonce,challenge,return_to,created_at,expires_at,app_bind,site)
         VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10)",
        params![id, APP_FLOW, state, rand_token("", 24), challenge, return_to, t, t + si::FLOW_SECS,
            token_hash(&bind), addr_site(&addr)],
    )?;
    let set = format!(
        "{FLOW_COOKIE}={bind}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age={}",
        si::FLOW_SECS
    );
    Ok(json_with_cookies(
        StatusCode::CREATED,
        json!({"url": format!("{}/signin/{id}", app.cfg.public_url.trim_end_matches('/'))}),
        &[set],
    ))
}

/// GET /app/signin/back?code&state: the app page itself; its script posts the code, the state and the verifier it
/// kept to /app/signin/finish (ORCH-3867 F1). Sets no cookie; the address with the code is never sent on.
async fn back() -> Response {
    let mut r = crate::api::app_file("text/html; charset=utf-8", include_str!("../web/app.html"));
    let h = r.headers_mut();
    h.insert(
        header::REFERRER_POLICY,
        HeaderValue::from_static("no-referrer"),
    );
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    r
}

/// POST /app/signin/finish `{code, state, code_verifier, shared}`: only now a web device and a session are made
/// (ORCH-3867 R1), and only for the browser that started (binding cookie) with the verifier it kept.
async fn finish(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Response> {
    browser_checks(&app.cfg.public_url, &h)?;
    let v = parse_body(&body)?;
    let (Some(code), Some(state), Some(verifier)) = (
        v["code"].as_str(),
        v["state"].as_str(),
        v["code_verifier"].as_str(),
    ) else {
        return Err(invalid_grant());
    };
    let shared = v["shared"].as_bool().unwrap_or(false);
    let bind = cookie_named(&h, FLOW_COOKIE).map(|b| token_hash(&b));
    let (person, pid, name, pname, sv, cont) = {
        let c = app.db.lock().unwrap();
        // spent on the first try, whatever goes wrong after
        let row: Option<(String, String, String, String, i64, String)> = c
        .query_row(
            "DELETE FROM signin_codes WHERE hash=?1 RETURNING flow,workspace,person,challenge,expires_at,amr",
            [token_hash(code)],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?)),
        )
        .optional()?;
        let Some((flow, ws, person, challenge, exp, amr)) = row else {
            return Err(invalid_grant());
        };
        // the sign-in's own code counts as fresh for the first 10 minutes (an outside account alone does not)
        let typed_code = serde_json::from_str::<Vec<String>>(&amr)
            .unwrap_or_default()
            .iter()
            .any(|a| a == "otp");
        let flow_row: Option<(String, Option<String>)> = c
            .query_row(
                "SELECT state, app_bind FROM signin_flows WHERE id=?1",
                [&flow],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?;
        let Some((fstate, fbind)) = flow_row else {
            return Err(invalid_grant());
        };
        let bound = matches!((&bind, &fbind), (Some(a), Some(b)) if ct_eq(a, b));
        if ws != APP_FLOW
            || exp <= now()
            || !ct_eq(&fstate, state)
            || !bound
            || !si::pkce_ok(verifier, &challenge)
        {
            return Err(invalid_grant());
        }
        let gen: Option<(i64, String)> = c
            .query_row("SELECT gen, name FROM people WHERE id=?1", [&person], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })
            .optional()?;
        let Some((gen, pname)) = gen else {
            return Err(invalid_grant());
        };
        // ORCH-4504: the person's "Phones and browsers" switch is off: no browser of theirs signs in
        if !devices_on(&c, &person)? {
            return Err(forbidden_code(
                "devices_off",
                "Phones and browsers are off for you. Ask your relay admin.",
            ));
        }
        let t = now();
        let pid = rand_id("ph_", 10);
        let name = device_name(&h);
        let reach = web_reach(&c, &person)?;
        let tx = c.unchecked_transaction()?;
        // the token hash only marks the device as set up: no token exists for it, the cookie is the way in
        c.execute(
        "INSERT INTO phones(id,name,workspaces,token_hash,created_at,last_seen,paired_at,kind,person_id)
         VALUES(?1,?2,?3,?4,?5,?5,?5,'web',?6)",
        params![pid, name, serde_json::to_string(&reach).unwrap(), token_hash(&rand_token("web_", 32)), t, person],
    )?;
        remember_device(&c, &pid)?;
        let sv = rand_token("", 32);
        // ORCH-4249: one-click continue only after a typed code, never on a shared computer
        let cont = (typed_code && !shared).then(|| rand_token("", 32));
        c.execute(
        "INSERT INTO web_sessions(hash,device,person,gen,shared,created_at,last_used,stepup_at,cont_hash) VALUES(?1,?2,?3,?4,?5,?6,?6,?7,?8)",
        params![token_hash(&sv), pid, person, gen, shared as i64, t, typed_code.then_some(t), cont.as_deref().map(token_hash)],
    )?;
        history(
            &c,
            "web_signin",
            &pname,
            &format!("{pname} signed in: {name}"),
        );
        if !reach.is_empty() {
            store::bump_and_hint(&c, &app.key, &reach)?;
        }
        tx.commit()?;
        (person, pid, name, pname, sv, cont)
    };
    // ORCH-5033: on its own task; the code is used up, so a slow Apple must not hold the answer back
    let (a, device) = (app.clone(), name.clone());
    let new_dev = pid.clone();
    tokio::spawn(async move { new_browser_note(&a, &person, &new_dev, &device).await });
    let mut cookies = vec![session_cookie(&sv, shared), clear_cookie(FLOW_COOKIE)];
    cookies.push(cont.as_deref().map_or_else(clear_continue, continue_cookie));
    Ok(json_with_cookies(
        StatusCode::OK,
        json!({"device": pid, "name": name, "person": pname}),
        &cookies,
    ))
}

/// "A new browser signed in: Chrome on Windows" to the person's other devices (phones with push).
async fn new_browser_note(app: &AppState, person: &str, new_dev: &str, name: &str) {
    let targets: Vec<(bool, String)> = {
        let c = app.db.lock().unwrap();
        c.prepare(
            "SELECT sandbox<>0, apns_token FROM phones WHERE person_id=?1 AND id<>?2 AND apns_token IS NOT NULL AND token_hash IS NOT NULL",
        )
        .and_then(|mut st| {
            st.query_map(params![person, new_dev], |r| Ok((r.get(0)?, r.get(1)?)))?
                .collect::<Result<Vec<_>, _>>()
        })
        .unwrap_or_else(|e| {
            tracing::warn!("new browser note: cannot read the phones of {person}: {e}");
            vec![]
        })
    };
    let payload = json!({"aps": {"alert": {"title": "orch", "body": format!("A new browser signed in: {name}")},
        "sound": "default"}});
    crate::phone::send_pushes(app, targets, &payload).await;
}

fn device_of(c: &Connection, h: &HeaderMap) -> Res<(String, String)> {
    let dev = vouched_device(h).ok_or_else(unauthorized)?;
    let person: Option<String> = c
        .query_row(
            "SELECT person_id FROM phones WHERE id=?1 AND kind='web'",
            [&dev],
            |r| r.get(0),
        )
        .optional()?
        .flatten();
    let person = person.ok_or_else(unauthorized)?;
    Ok((dev, person))
}

/// GET /app/me: who is signed in here, and what this browser still needs (a key, a fresh code).
/// An old browser link (bearer token) learns when it stops.
async fn me(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    if vouched_device(&h).is_none() && crate::auth::bearer(&h).is_some() {
        let (pid, _, _) = crate::auth::phone(&c, &h)?;
        let kind: String =
            c.query_row("SELECT kind FROM phones WHERE id=?1", [&pid], |r| r.get(0))?;
        return Ok(Json(
            json!({"kind": kind, "old_link_ends": (kind == "browser").then(|| fmt_time(old_links_end(&c)))}),
        ));
    }
    let (dev, person) = device_of(&c, &h)?;
    let (pname, dname, key, shared): (String, String, Option<String>, bool) = c.query_row(
        "SELECT p.name, d.name, d.sign_key, COALESCE((SELECT MAX(shared) FROM web_sessions WHERE device=d.id),0)=1
         FROM phones d JOIN people p ON p.id=d.person_id WHERE d.id=?1",
        [&dev],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
    )?;
    let ws: Vec<Value> = web_reach(&c, &person)?
        .iter()
        .filter_map(|w| store::ws_name(&c, w).map(|n| json!({"id": w, "name": n})))
        .collect();
    // the person's own devices, this one included, so the page tells their lines from another person's (ORCH-5459)
    let own = reads(&c, &dev)?.ids;
    Ok(Json(
        json!({"kind": "web", "device": dev, "devices": own, "name": dname, "person": pname, "shared": shared,
        "has_key": key.is_some(), "stepped_up": stepped_up(&c, &dev), "workspaces": ws,
        "push_key": crate::webpush::vapid_public(&app.key), "push_on": push_on_for(&c, &dev)}),
    ))
}

/// POST /app/key `{public_key, t, proof}`: the browser's own Ed25519 key (proof of possession: a signature over
/// `orch-web-key-v1\n<device>\n<public_key>\n<t>`). A browser that has a key already replaces it only after a fresh
/// authenticator code (re-key); the old key is gone at once.
async fn register_key(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let (dev, _) = device_of(&c, &h)?;
    let pk = v["public_key"].as_str().unwrap_or("");
    let raw = crate::signkeys::parse_public(pk).map_err(invalid)?;
    let t = v["t"].as_i64().unwrap_or(0);
    if now().saturating_sub(t).saturating_abs() > PROOF_SKEW {
        return Err(invalid("The key's proof is too old. Reload the page."));
    }
    let sig = v["proof"]
        .as_str()
        .and_then(|s| B64URL.decode(s).ok())
        .and_then(|s| ed25519_dalek::Signature::from_slice(&s).ok())
        .ok_or_else(|| invalid("`proof` is a base64url Ed25519 signature."))?;
    let vk = ed25519_dalek::VerifyingKey::from_bytes(&raw).map_err(|_| invalid("Bad key."))?;
    vk.verify_strict(
        format!("orch-web-key-v1\n{dev}\n{pk}\n{t}").as_bytes(),
        &sig,
    )
    .map_err(|_| invalid("The proof does not match the key."))?;
    let had: Option<String> = c
        .query_row("SELECT sign_key FROM phones WHERE id=?1", [&dev], |r| {
            r.get(0)
        })
        .optional()?
        .flatten();
    if had.as_deref() == Some(pk) {
        return Ok(Json(json!({"key_id": crate::signkeys::key_id(&raw)})));
    }
    // a first key too (outside review): a stolen cookie alone cannot put its own key in before the browser does
    if !stepped_up(&c, &dev) {
        return Err(step_up_needed());
    }
    crate::phonekeys::set_on_pair(&c, &dev, Some(pk))?;
    let (pname, dname): (String, String) = c.query_row(
        "SELECT p.name, d.name FROM phones d JOIN people p ON p.id=d.person_id WHERE d.id=?1",
        [&dev],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    history(
        &c,
        "web_key",
        &pname,
        &format!(
            "{} key for {dname}",
            if had.is_some() { "New" } else { "First" }
        ),
    );
    let ws = store::phone_workspaces(&c, &dev);
    if !ws.is_empty() {
        store::bump_and_hint(&c, &app.key, &ws)?;
    }
    Ok(Json(json!({"key_id": crate::signkeys::key_id(&raw)})))
}

/// POST /app/stepup `{code}`: a fresh authenticator (or recovery) code; good for `STEP_UP_SECS`.
async fn step_up(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Response> {
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let (dev, person) = device_of(&c, &h)?;
    let k = si::code_key(&person);
    if si::person_blocked(&c, &k) {
        return Err(limited(
            "Too many wrong codes. Wait 15 minutes, then try again.",
        ));
    }
    if !si::check_second(&c, &app.key, &person, v["code"].as_str().unwrap_or(""))? {
        si::fail(&c, &k);
        return Err(ApiError {
            status: StatusCode::FORBIDDEN,
            code: "wrong_code",
            message: "That code is not right. Use the newest code in your app, or one of your recovery codes.".into(),
        });
    }
    // a right code starts the count of wrong ones again, as at the sign-in (signin_pages::code_step)
    si::clear_failures(&c, &k);
    c.execute(
        "UPDATE web_sessions SET stepup_at=?2 WHERE device=?1",
        params![dev, now()],
    )?;
    // ORCH-4249: a fresh code starts the 7 days of one-click continue again (a new cookie; not on a shared computer)
    let cont = (!shared_session(&c, &dev)).then(|| rand_token("", 32));
    if let Some(v) = &cont {
        c.execute(
            "UPDATE web_sessions SET cont_hash=?2 WHERE device=?1 AND shared=0",
            params![dev, token_hash(v)],
        )?;
    }
    Ok(json_with_cookies(
        StatusCode::OK,
        json!({"until": fmt_time(now() + STEP_UP_SECS)}),
        &cont
            .as_deref()
            .map(continue_cookie)
            .into_iter()
            .collect::<Vec<_>>(),
    ))
}

/// POST /app/shared `{on}`: the person changes "This is a shared computer" in Settings (ORCH-4141). On: this
/// browser's sessions end when the browser closes (a cookie without Max-Age) and at most `SHARED_MAX` after they
/// began; a session already older than that is not turned into one (the browser signs in again instead). Off: the
/// cookie lasts the normal time again. The page keeps or drops its own copies to match.
async fn set_shared(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Response> {
    let v = parse_body(&body)?;
    let on = v["on"]
        .as_bool()
        .ok_or_else(|| invalid("on must be true or false"))?;
    let c = app.db.lock().unwrap();
    let (dev, person) = device_of(&c, &h)?;
    let value = cookie_named(&h, SESSION_COOKIE).ok_or_else(unauthorized)?;
    let hash = token_hash(&value);
    if on {
        let created: i64 = c.query_row(
            "SELECT created_at FROM web_sessions WHERE hash=?1 AND device=?2",
            params![hash, dev],
            |r| r.get(0),
        )?;
        if created + SHARED_MAX <= now() + 60 {
            return Err(ApiError {
                status: StatusCode::CONFLICT,
                code: "too_old",
                message: "This sign-in is too old for that. Sign out, then sign in again with This is a shared computer ticked.".into(),
            });
        }
    }
    // Off makes the session last the long time: on a shared computer the next person at it could do that with the
    // open page, so it takes a fresh authenticator code (security review, ORCH-4141).
    if !on && !stepped_up(&c, &dev) {
        return Err(step_up_needed());
    }
    let n = c.execute(
        "UPDATE web_sessions SET shared=?3 WHERE hash=?1 AND device=?2",
        params![hash, dev, on as i64],
    )?;
    if n != 1 {
        return Err(unauthorized());
    }
    // a shared computer keeps nothing, so it gets no notifications either (ORCH-4142)
    if on {
        c.execute("UPDATE phones SET web_push=NULL WHERE id=?1", [&dev])?;
        // and no one-click continue (ORCH-4249)
        c.execute(
            "UPDATE web_sessions SET cont_hash=NULL WHERE device=?1",
            [&dev],
        )?;
    }
    let dname: String = c
        .query_row("SELECT name FROM phones WHERE id=?1", [&dev], |r| r.get(0))
        .unwrap_or_default();
    let pname: String = c
        .query_row("SELECT name FROM people WHERE id=?1", [&person], |r| {
            r.get(0)
        })
        .unwrap_or_default();
    history(
        &c,
        "web_shared",
        &pname,
        &format!(
            "{pname} marked {dname} as {}",
            if on {
                "a shared computer"
            } else {
                "their own computer"
            }
        ),
    );
    Ok(json_with_cookies(
        StatusCode::OK,
        json!({"shared": on}),
        &if on {
            vec![session_cookie(&value, on), clear_continue()]
        } else {
            vec![session_cookie(&value, on)]
        },
    ))
}

// ---------- notifications (ORCH-4142) ----------

fn push_on_for(c: &Connection, dev: &str) -> bool {
    c.query_row(
        "SELECT web_push IS NOT NULL FROM phones WHERE id=?1",
        [dev],
        |r| r.get(0),
    )
    .unwrap_or(false)
}

fn shared_session(c: &Connection, dev: &str) -> bool {
    c.query_row(
        "SELECT COALESCE(MAX(shared),0)=1 FROM web_sessions WHERE device=?1",
        [dev],
        |r| r.get(0),
    )
    .unwrap_or(false)
}

/// `POST /v1/phone/push` `{webpush: {endpoint, keys: {p256dh, auth}}}` from a web-app browser (its proof checked by
/// `session_layer`): its notification address, only to a known push service, never on a shared computer.
pub fn push_on(app: &AppState, h: &HeaderMap, v: &Value) -> Res<StatusCode> {
    let c = app.db.lock().unwrap();
    let (dev, _) = device_of(&c, h)?;
    if shared_session(&c, &dev) {
        return Err(ApiError {
            status: StatusCode::CONFLICT,
            code: "shared_computer",
            message: "A shared computer gets no notifications.".into(),
        });
    }
    let sub = crate::webpush::parse_sub(v).map_err(invalid)?;
    c.execute(
        "UPDATE phones SET web_push=?2 WHERE id=?1",
        params![dev, crate::webpush::seal_sub(&app.key, &dev, &sub)],
    )?;
    Ok(StatusCode::NO_CONTENT)
}

/// `DELETE /v1/phone/push`: this browser gets no more notifications.
pub async fn push_off(State(app): State<AppState>, h: HeaderMap) -> Res<StatusCode> {
    let c = app.db.lock().unwrap();
    let (dev, _) = device_of(&c, &h)?;
    c.execute("UPDATE phones SET web_push=NULL WHERE id=?1", [&dev])?;
    Ok(StatusCode::NO_CONTENT)
}

/// POST /app/signout: this browser's session and device end.
async fn signout(State(app): State<AppState>, h: HeaderMap) -> Res<Response> {
    let c = app.db.lock().unwrap();
    if let Ok((dev, person)) = device_of(&c, &h) {
        let (pname, dname): (String, String) = c
            .query_row(
                "SELECT p.name, d.name FROM phones d JOIN people p ON p.id=d.person_id WHERE d.id=?1",
                [&dev],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .unwrap_or((person.clone(), String::new()));
        end_device(&c, &dev, Some(&app.key))?;
        history(
            &c,
            "web_signout",
            &pname,
            &format!("{pname} signed out: {dname}"),
        );
        // a waiting inbox hears of it at once
        app.notify.notify_waiters();
    }
    Ok(json_with_cookies(
        StatusCode::OK,
        json!({"signed_out": true}),
        &[clear_cookie(SESSION_COOKIE), clear_continue()],
    ))
}

/// POST /app/signout-all (ORCH-4249): "Sign out on every browser": every web-app browser of this person ends at
/// once, this one too (and with them one-click continue), and the person's generation goes up like at a Reset
/// (password and authenticator stay): every dashboard ends its relay sign-in at its next check (at most 10
/// minutes) and the switcher lists end. The phone keeps its own pairing.
async fn signout_all(State(app): State<AppState>, h: HeaderMap) -> Res<Response> {
    let c = app.db.lock().unwrap();
    let (_, person) = device_of(&c, &h)?;
    let devs: Vec<String> = c
        .prepare("SELECT id FROM phones WHERE kind='web' AND person_id=?1")?
        .query_map([&person], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    let tx = c.unchecked_transaction()?;
    for d in &devs {
        end_device(&c, d, Some(&app.key))?;
    }
    c.execute("UPDATE people SET gen=gen+1 WHERE id=?1", [&person])?;
    // like a Reset: a code not yet exchanged and a sign-in in progress end too (else they would hand a dashboard a
    // ticket of the new generation)
    c.execute("DELETE FROM signin_codes WHERE person=?1", [&person])?;
    c.execute(
        "UPDATE signin_flows SET step='done' WHERE person=?1 AND step!='done'",
        [&person],
    )?;
    tx.commit()?;
    app.notify.notify_waiters();
    let pname: String = c
        .query_row("SELECT name FROM people WHERE id=?1", [&person], |r| {
            r.get(0)
        })
        .unwrap_or_default();
    history(
        &c,
        "web_signout",
        &pname,
        &format!("{pname} signed out on every browser ({})", devs.len()),
    );
    Ok(json_with_cookies(
        StatusCode::OK,
        json!({"signed_out": devs.len()}),
        &[clear_cookie(SESSION_COOKIE), clear_continue()],
    ))
}

/// The admin signs a browser out (People page). Returns false when there is no such browser.
pub fn admin_signout(
    c: &Connection,
    key: &crate::crypto::Key,
    dev: &str,
) -> rusqlite::Result<bool> {
    let row: Option<(String, Option<String>)> = c
        .query_row(
            "SELECT d.name, p.name FROM phones d LEFT JOIN people p ON p.id=d.person_id WHERE d.id=?1 AND d.kind='web'",
            [dev],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let Some((dname, pname)) = row else {
        return Ok(false);
    };
    end_device(c, dev, Some(key))?;
    history(
        c,
        "web_signout",
        "admin",
        &format!(
            "The admin signed out {dname} of {}",
            pname.unwrap_or_default()
        ),
    );
    Ok(true)
}

/// The browsers of a person, for the People page: `[{id, name, last_seen, online}]`.
pub fn browsers_of(c: &Connection, person: &str) -> rusqlite::Result<Vec<Value>> {
    let mut st = c.prepare(
        "SELECT id, name, last_seen FROM phones WHERE kind='web' AND person_id=?1 ORDER BY COALESCE(last_seen,0) DESC",
    )?;
    let t = now();
    let out = st
        .query_map([person], |r| {
            let seen: Option<i64> = r.get(2)?;
            Ok(
                json!({"id": r.get::<_, String>(0)?, "name": r.get::<_, String>(1)?,
                "last_seen": seen.map(fmt_time), "online": seen.is_some_and(|s| t - s < 300)}),
            )
        })?
        .collect::<Result<_, _>>()?;
    Ok(out)
}

/// The step-up rule on a device's answer or decision (v2, both paths): a web device needs a fresh code for
/// Always, a command approval and Merge / Put it live.
pub fn check_step_up(c: &Connection, key: &crate::crypto::Key, pid: &str, msg: &Value) -> Res<()> {
    if !is_web(c, pid) || stepped_up(c, pid) {
        return Ok(());
    }
    let item = match msg["reply_to"].as_str() {
        Some(rt) => crate::msgv2::stored(c, key, rt)?.unwrap_or_default(),
        None => Value::Null,
    };
    if answer_needs_step_up(&item, msg) {
        return Err(step_up_needed());
    }
    Ok(())
}

/// Does a text hold a word that approves something lasting or live (any word, not only the first)?
fn risky_text(t: &str) -> bool {
    let t = t.trim().to_lowercase().replace(['_', '-'], " ");
    let words: Vec<&str> = t
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect();
    words.iter().any(|w| {
        matches!(
            *w,
            "always" | "accept" | "merge" | "publish" | "deploy" | "release" | "ship"
        ) || w.starts_with("allow")
            || w.starts_with("approv")
    }) || t.contains("put it live")
        || t.contains("put live")
        || t.contains("go live")
}

/// What a workspace sees as a device's kind: a web app browser is a "browser", as the old browser links were, so a
/// workspace of any version words it right ("in the browser") and never takes it for a phone.
pub fn outward_kind(kind: &str) -> &str {
    if kind == "web" {
        "browser"
    } else {
        kind
    }
}

/// The same rule on an answer of the old path (a text answer to a v1 question, `question` its body, `verdict` the
/// swipe of a review card). The words alone are not enough: a swipe that approves (`ok`), and any answer that is
/// not exactly a refusal to a question that asks for a permission (`scope`), a review, or offers Always, Allow,
/// Approve, Accept or Merge, need a fresh code. Any risky word in the answer needs one too.
pub fn check_step_up_v1(
    c: &Connection,
    pid: &str,
    question: &Value,
    answer: &str,
    verdict: &Value,
) -> Res<()> {
    if !is_web(c, pid) || stepped_up(c, pid) {
        return Ok(());
    }
    if !verdict.is_null() && verdict["verdict"] != "no" && verdict["verdict"] != "talk" {
        return Err(step_up_needed());
    }
    let a = answer.trim().to_lowercase();
    let asks = question.get("scope").is_some_and(|s| !s.is_null())
        || question.get("review").is_some_and(|s| !s.is_null())
        || question["options"]
            .as_array()
            .is_some_and(|o| o.iter().filter_map(|x| x.as_str()).any(risky_text));
    // only an exact refusal word counts as one ("no, merge it" is not a refusal)
    let refusal = [
        "no", "deny", "not now", "not_now", "cancel", "stop", "refuse", "changes", "don't", "none",
    ]
    .contains(&a.as_str());
    if risky_text(&a) || (asks && !refusal) {
        return Err(step_up_needed());
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn step_up_covers_always_command_approvals_and_merge_only() {
        let cmd = json!({"kind": "command"});
        let req = json!({"kind": "request", "request": {"options": [
            {"id": "a", "label": "Merge"}, {"id": "b", "label": "Not yet"}, {"id": "c", "label": "Put it live"}]}});
        let dec = |c: &str| json!({"subtype": "decision", "decision": {"choice": c}});
        let ans = |o: &str| json!({"subtype": "answer", "answer": {"option": o}});
        assert!(answer_needs_step_up(&req, &dec("always")));
        assert!(answer_needs_step_up(&cmd, &dec("always")));
        assert!(answer_needs_step_up(&cmd, &dec("allow_once")));
        assert!(!answer_needs_step_up(&req, &dec("allow_once")));
        assert!(!answer_needs_step_up(&cmd, &dec("no")));
        assert!(answer_needs_step_up(&req, &ans("a")));
        assert!(answer_needs_step_up(&req, &ans("c")));
        assert!(!answer_needs_step_up(&req, &ans("b")));
        assert!(answer_needs_step_up(&Value::Null, &ans("merge")));
        assert!(!answer_needs_step_up(&Value::Null, &ans("emerge")));
        // fail closed (outside review): an unknown choice, Allow once on a card the relay cannot find, other go words
        assert!(answer_needs_step_up(&req, &dec("allow_session")));
        assert!(answer_needs_step_up(&Value::Null, &dec("allow_once")));
        assert!(!answer_needs_step_up(&Value::Null, &dec("deny")));
        assert!(answer_needs_step_up(&Value::Null, &ans("deploy")));
        let said =
            json!({"subtype": "answer", "answer": {"option": "b", "text": "approve and ship it"}});
        assert!(answer_needs_step_up(&req, &said));
    }

    #[test]
    fn device_names() {
        let h = |ua: &str| {
            let mut m = HeaderMap::new();
            m.insert("user-agent", HeaderValue::from_str(ua).unwrap());
            device_name(&m)
        };
        assert_eq!(h("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15"), "Safari on Mac");
        assert_eq!(
            h("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36 Edg/131.0"),
            "Edge on Windows"
        );
        assert_eq!(
            h("Mozilla/5.0 (Linux; Android 14) Chrome/131.0 Mobile Safari/537.36"),
            "Chrome on Android"
        );
        assert_eq!(h(""), "A browser");
    }

    // Found by reading: on a phone Firefox and Edge were named Safari or Chrome, in the list of browsers and in
    // the "A new browser signed in" notice.
    #[test]
    fn device_names_of_firefox_and_edge_on_a_phone() {
        let h = |ua: &str| {
            let mut m = HeaderMap::new();
            m.insert("user-agent", HeaderValue::from_str(ua).unwrap());
            device_name(&m)
        };
        assert_eq!(h("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) FxiOS/133.0 Mobile/15E148 Safari/605.1.15"), "Firefox on iPhone");
        assert_eq!(h("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 EdgiOS/131.0.2903.68 Mobile/15E148 Safari/605.1.15"), "Edge on iPhone");
        assert_eq!(h("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36 EdgA/131.0.0.0"), "Edge on Android");
        assert_eq!(h("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/131.0 Mobile/15E148 Safari/604.1"), "Chrome on iPhone");
    }

    // Found by reading: the proof's time is any number the client writes. The age was counted with a plain minus:
    // a far-off negative time overflowed (a crash with the database held in a checked build; in the shipped build
    // the age wrapped to "not old", so such a proof never ran out).
    #[test]
    fn a_proof_with_a_far_off_time_is_refused_not_a_crash() {
        use ed25519_dalek::Signer;
        let c = Connection::open_in_memory().unwrap();
        c.execute_batch(
            "CREATE TABLE phones(id TEXT PRIMARY KEY, sign_key TEXT);
             CREATE TABLE web_sigs(hash TEXT PRIMARY KEY, at INTEGER NOT NULL)",
        )
        .unwrap();
        let sk = ed25519_dalek::SigningKey::from_bytes(&[7u8; 32]);
        let pk = B64URL.encode(sk.verifying_key().to_bytes());
        c.execute("INSERT INTO phones(id,sign_key) VALUES('ph_a',?1)", [&pk])
            .unwrap();
        let (method, path, body) = ("PATCH", "/v1/phone/settings", b"{}".as_slice());
        let call = |t: i64| {
            let sig = sk.sign(proof_text(method, path, body, t).as_bytes());
            let mut h = HeaderMap::new();
            let v = format!("{t}.{}", B64URL.encode(sig.to_bytes()));
            h.insert("x-orch-proof", HeaderValue::from_str(&v).unwrap());
            check_proof(&c, "ph_a", &h, method, path, body).map_err(|e| e.code)
        };
        assert_eq!(call(now()), Ok(()), "a proof made now is taken");
        assert_eq!(call(now() - PROOF_SKEW - 5), Err("proof_needed"));
        assert_eq!(call(now() + PROOF_SKEW + 5), Err("proof_needed"));
        for t in [i64::MIN, i64::MIN + now(), i64::MAX] {
            assert_eq!(call(t), Err("proof_needed"), "time {t}");
        }
    }
}
