//! ORCH-2798 (owner, 2 Dec): devices and workspaces come and go. A phone or browser with no contact for
//! `phone_days` (default 7) is removed and must be paired again; a workspace with no contact for
//! `workspace_days` (default 30) is unlinked and must be linked again (relay admin > New token). Both limits
//! are relay settings. A warning comes first: a few days before, the device gets a push (phones), its
//! workspaces get a refresh-hint so their dashboards and `orch relay status` show it, and the relay admin shows
//! last contact and days left. Nothing is removed without a warning at least `warn_secs` earlier, so a relay
//! that turns this on never removes anything at once. Any contact (a signed-in call) clears the warning.
//! After removal nothing is stored or sent for it: a removed phone has no row (every `ph_…` send is refused
//! with its name and why, from `removed_devices`), an unlinked workspace cannot sign in and every message to
//! it is refused.
use crate::crypto::Key;
use crate::state::AppState;
use crate::store;
use crate::util::*;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};

pub const DAY: i64 = 24 * 3600;
pub const PHONE_DAYS: i64 = 7;
pub const WORKSPACE_DAYS: i64 = 30;
/// The longest warning: "a few days" before removal.
pub const WARN_DAYS: i64 = 3;
/// The largest limit the admin may set (a year).
pub const MAX_DAYS: i64 = 365;
/// How often the relay looks (seconds).
pub const SWEEP_SECS: u64 = 600;
/// How long the relay remembers a removed device, to name it in a refusal.
pub const REMEMBER_SECS: i64 = 90 * DAY;
const SETTING: &str = "idle_limits";

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(
        "CREATE TABLE IF NOT EXISTS removed_devices(id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
            removed_at INTEGER NOT NULL, why TEXT NOT NULL, days INTEGER);",
    )
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Limits {
    pub phone_days: i64,
    pub workspace_days: i64,
}

impl Limits {
    pub fn json(&self) -> Value {
        json!({"phone_days": self.phone_days, "workspace_days": self.workspace_days,
            "phone_warn_days": warn_secs(self.phone_days * DAY) as f64 / DAY as f64,
            "workspace_warn_days": warn_secs(self.workspace_days * DAY) as f64 / DAY as f64})
    }
}

impl Default for Limits {
    fn default() -> Self {
        Limits {
            phone_days: PHONE_DAYS,
            workspace_days: WORKSPACE_DAYS,
        }
    }
}

/// The saved limits; the defaults only where the admin never saved one. An error when the setting cannot be read or
/// is damaged: whoever removes by these limits must stop then, the admin may have set longer ones (ORCH-5033).
pub fn read_limits(c: &Connection) -> Result<Limits, String> {
    let v: Option<Vec<u8>> = c
        .query_row("SELECT v FROM settings WHERE k=?1", [SETTING], |r| r.get(0))
        .optional()
        .map_err(|e| e.to_string())?;
    let Some(v) = v else {
        return Ok(Limits::default());
    };
    let v: Value = serde_json::from_slice(&v).map_err(|e| e.to_string())?;
    if !v.is_object() {
        return Err("not an object".into());
    }
    let day = |k: &str, d: i64| match v.get(k) {
        None => Ok(d),
        Some(n) => n
            .as_i64()
            .filter(|n| (1..=MAX_DAYS).contains(n))
            .ok_or_else(|| format!("`{k}` is not a number of days from 1 to {MAX_DAYS}")),
    };
    Ok(Limits {
        phone_days: day("phone_days", PHONE_DAYS)?,
        workspace_days: day("workspace_days", WORKSPACE_DAYS)?,
    })
}

/// The limits to show (admin, cards): the defaults when the saved ones cannot be read. Nothing is removed by these
/// then (`sweep_db` reads them with `read_limits`).
pub fn limits(c: &Connection) -> Limits {
    read_limits(c).unwrap_or_default()
}

/// Validate and save the admin's limits (each 1 to 365 days; a missing one keeps its value, so both are needed when
/// the saved ones cannot be read).
pub fn set_limits(c: &Connection, v: &Value) -> Result<Limits, String> {
    let mut l = match read_limits(c) {
        Ok(l) => l,
        Err(_) if v.get("phone_days").is_some() && v.get("workspace_days").is_some() => {
            Limits::default()
        }
        Err(_) => {
            return Err(
                "The saved limits cannot be read. Send both `phone_days` and `workspace_days`."
                    .into(),
            )
        }
    };
    for (k, slot) in [
        ("phone_days", &mut l.phone_days),
        ("workspace_days", &mut l.workspace_days),
    ] {
        match v.get(k) {
            None => {}
            Some(n) => match n.as_i64().filter(|n| (1..=MAX_DAYS).contains(n)) {
                Some(n) => *slot = n,
                None => {
                    return Err(format!(
                        "`{k}` is a whole number of days from 1 to {MAX_DAYS}."
                    ))
                }
            },
        }
    }
    let raw = serde_json::to_vec(
        &json!({"phone_days": l.phone_days, "workspace_days": l.workspace_days}),
    )
    .unwrap_or_default();
    c.execute(
        "INSERT INTO settings(k,v) VALUES(?1,?2) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
        params![SETTING, raw],
    )
    .map_err(|e| e.to_string())?;
    Ok(l)
}

/// The warning comes this long before removal: WARN_DAYS, or half the limit when the limit is shorter.
pub fn warn_secs(limit_secs: i64) -> i64 {
    (WARN_DAYS * DAY).min(limit_secs / 2)
}

/// When the relay removes it unless it makes contact: `limit` after the last contact, but never earlier than a
/// full warning (`warned` = when it was warned; not warned yet = the warning starts at the next look).
pub fn until(base: i64, warned: Option<i64>, limit: i64, at: i64) -> i64 {
    let warn = warn_secs(limit);
    let due = base + limit;
    match warned {
        Some(w) => due.max(w + warn),
        None => due.max(at + warn),
    }
}

/// `{last_contact, idle_until, days_left, idle_warning}` for a card (admin and directory).
fn info(base: i64, last_seen: Option<i64>, warned: Option<i64>, limit: i64) -> Value {
    let at = now();
    let u = until(base, warned, limit, at);
    let left = ((u - at).max(0) + DAY - 1) / DAY;
    json!({"last_contact": last_seen.map(fmt_time), "idle_until": fmt_time(u), "days_left": left,
        "idle_warning": warned.is_some()})
}

/// The idle fields of one phone or browser (by id), or an empty object for an unknown one.
pub fn phone_info(c: &Connection, pid: &str) -> Value {
    let lim = limits(c).phone_days * DAY;
    c.query_row(
        "SELECT MAX(COALESCE(last_seen,0),created_at),last_seen,idle_warned_at FROM phones WHERE id=?1",
        [pid],
        |r| Ok(info(r.get(0)?, r.get(1)?, r.get(2)?, lim)),
    )
    .optional()
    .ok()
    .flatten()
    .unwrap_or_else(|| json!({}))
}

/// The idle fields of one workspace, plus `unlinked` (the time it was unlinked, or null).
pub fn ws_info(c: &Connection, ws: &str) -> Value {
    let lim = limits(c).workspace_days * DAY;
    c.query_row(
        "SELECT MAX(COALESCE(last_seen,0),created_at,COALESCE(linked_at,0)),last_seen,idle_warned_at,unlinked_at
         FROM workspaces WHERE id=?1",
        [ws],
        |r| {
            let mut v = info(r.get(0)?, r.get(1)?, r.get(2)?, lim);
            let gone: Option<i64> = r.get(3)?;
            v["unlinked_at"] = gone.map(fmt_time).into();
            if gone.is_some() {
                v["days_left"] = 0.into();
                v["idle_until"] = Value::Null;
            }
            Ok(v)
        },
    )
    .optional()
    .ok()
    .flatten()
    .unwrap_or_else(|| json!({}))
}

/// Add the idle fields to a card that has an `id` (`ph_…` or `ws_…`).
pub fn add_to(c: &Connection, card: &mut Value) {
    let id = card["id"].as_str().unwrap_or("").to_string();
    let extra = if id.starts_with("ph_") {
        phone_info(c, &id)
    } else {
        ws_info(c, &id)
    };
    if let (Some(o), Some(e)) = (card.as_object_mut(), extra.as_object()) {
        for (k, v) in e {
            o.insert(k.clone(), v.clone());
        }
    }
}

/// True when the relay unlinked this workspace for silence: it cannot sign in and nothing is stored for it.
pub fn unlinked(c: &Connection, ws: &str) -> bool {
    c.query_row(
        "SELECT unlinked_at IS NOT NULL FROM workspaces WHERE id=?1",
        [ws],
        |r| r.get::<_, bool>(0),
    )
    .optional()
    .ok()
    .flatten()
    .unwrap_or(false)
}

/// The refusal for a message to an unlinked workspace (named, with the step to link it again).
pub fn unlinked_refusal(c: &Connection, ws: &str) -> String {
    let name = store::ws_name(c, ws).unwrap_or_else(|| ws.to_string());
    format!(
        "{name} was unlinked from the relay after a long time without contact, so nothing is kept for it. Ask the admin to link it again: in the relay admin, open it and choose Replace access key."
    )
}

/// Record a removed phone or browser, so a later send to it says which one and why.
pub fn remember_removed(c: &Connection, pid: &str, why: &str, days: Option<i64>) {
    let row: Option<(String, String)> = c
        .query_row("SELECT name,kind FROM phones WHERE id=?1", [pid], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })
        .optional()
        .ok()
        .flatten();
    if let Some((name, kind)) = row {
        let _ = c.execute(
            "INSERT OR REPLACE INTO removed_devices(id,name,kind,removed_at,why,days) VALUES(?1,?2,?3,?4,?5,?6)",
            params![pid, name, kind, now(), why, days],
        );
    }
}

/// Why a message from workspace `sender` to phone `pid` is refused, naming the phone (name and id) and the
/// one step that fixes it (ORCH-2797: the old text named no phone).
pub fn phone_refusal(c: &Connection, pid: &str, sender: &str) -> String {
    let from = store::ws_name(c, sender).unwrap_or_default();
    // a browser of the web app (kind "web") is a browser here too, as workspaces see it
    let word = |k: &str| match crate::webapp::outward_kind(k) {
        "browser" => "browser",
        _ => "phone",
    };
    let row: Option<(String, String, bool)> = c
        .query_row(
            "SELECT name,kind,token_hash IS NOT NULL FROM phones WHERE id=?1",
            [pid],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()
        .ok()
        .flatten();
    if let Some((name, kind, paired)) = row {
        let w = word(&kind);
        // ORCH-4504: the workspace was taken off this device's list (by the device or by the workspace). That stays
        // whatever its person may, until the device is removed and comes back.
        let dropped = c
            .query_row(
                "SELECT 1 FROM phone_drops WHERE phone=?1 AND ws=?2",
                [pid, sender],
                |_| Ok(()),
            )
            .optional()
            .ok()
            .flatten()
            .is_some();
        return if paired && dropped {
            let again = if w == "browser" {
                "let its person sign in again"
            } else {
                "pair it again with a new code"
            };
            format!(
                "The {w} \"{name}\" ({pid}) is not paired with {from}: {from} was taken off its list. In the relay admin, open Phones and browsers, remove this {w} and {again}, then run `orch relay refresh`."
            )
        } else if paired {
            // a device reaches what its person may: the admin gives access on People, there is no list to tick
            format!(
                "The {w} \"{name}\" ({pid}) is not paired with {from}. In the relay admin, open People and give its person a right on {from}, then run `orch relay refresh`."
            )
        } else {
            format!(
                "The {w} \"{name}\" ({pid}) is signed out, so it gets nothing. Pair it again (relay admin > Phones), then run `orch relay refresh`."
            )
        };
    }
    let gone: Option<(String, String, String, Option<i64>)> = c
        .query_row(
            "SELECT name,kind,why,days FROM removed_devices WHERE id=?1",
            [pid],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
        )
        .optional()
        .ok()
        .flatten();
    match gone {
        Some((name, kind, why, days)) => {
            let w = word(&kind);
            let how = if why == "idle" {
                format!("after {} days without contact", days.unwrap_or(PHONE_DAYS))
            } else {
                "in the relay admin".into()
            };
            format!(
                "The {w} \"{name}\" ({pid}) was removed {how}, so nothing is kept for it. Pair it again with a new code (relay admin > Phones), then run `orch relay refresh`."
            )
        }
        None => format!(
            "The phone {pid} is not on this relay. Run `orch relay refresh` to get the current list of phones."
        ),
    }
}

/// Remove a phone or browser with everything that is only its own (the admin's Remove does the same).
/// Returns the workspaces that listed it (they refresh their phone list).
pub fn remove_phone(c: &Connection, pid: &str) -> rusqlite::Result<Vec<String>> {
    let old = store::phone_workspaces(c, pid);
    c.execute("DELETE FROM phones WHERE id=?1", [pid])?;
    store::forget_phone_mutes(c, pid);
    c.execute("DELETE FROM phone_mutes WHERE phone=?1", [pid])?;
    c.execute("DELETE FROM pair_codes WHERE phone_id=?1", [pid])?;
    c.execute("DELETE FROM phone_drops WHERE phone=?1", [pid])?;
    // its id is never used again: what it said it reads, its retry ids and its read marks would stay for good
    crate::msgv2::clear_caps(c, pid)?;
    c.execute("DELETE FROM phone_client_ids WHERE phone=?1", [pid])?;
    c.execute(
        "DELETE FROM read_marks WHERE reader=?1",
        [format!("human:{pid}")],
    )?;
    // ORCH-4940: the person's next browser still reads what this device could read
    c.execute(
        "UPDATE person_devices SET ended_at=?2 WHERE device=?1",
        rusqlite::params![pid, now()],
    )?;
    Ok(old)
}

/// What one look found: pushes to send (outside the database lock).
#[derive(Default, Debug)]
pub struct Swept {
    pub warned_phones: Vec<String>,
    pub removed_phones: Vec<String>,
    pub warned_workspaces: Vec<String>,
    pub unlinked_workspaces: Vec<String>,
    pub pushes: Vec<(bool, String, Value)>,
}

/// (id, name, last contact or added, warned at, push token, sandbox, paired)
type PhoneRow = (String, String, i64, Option<i64>, Option<String>, bool, bool);

/// One look at `at`: warn what is close to its limit, remove what passed it after a full warning. All of it or
/// nothing (ORCH-5033): a warning time saved without its push would let the device go without a warning. With limits
/// that cannot be read nothing is warned or removed.
pub fn sweep_db(c: &Connection, key: &Key, at: i64) -> rusqlite::Result<Swept> {
    let l = match read_limits(c) {
        Ok(l) => l,
        Err(e) => {
            tracing::warn!("the idle limits cannot be read, nothing is removed: {e}. Save both limits again in the relay admin (When unused).");
            return Ok(Swept::default());
        }
    };
    let tx = c.unchecked_transaction()?;
    let out = sweep_with(&tx, key, at, l)?;
    tx.commit()?;
    Ok(out)
}

fn sweep_with(c: &Connection, key: &Key, at: i64, l: Limits) -> rusqlite::Result<Swept> {
    let mut out = Swept::default();
    let mut hint: Vec<String> = vec![];
    // phones and browsers
    let plim = l.phone_days * DAY;
    let rows: Vec<PhoneRow> = c
        .prepare(
            "SELECT id,name,MAX(COALESCE(last_seen,0),created_at),idle_warned_at,apns_token,sandbox<>0,
                token_hash IS NOT NULL FROM phones",
        )?
        .query_map([], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?, r.get(6)?))
        })?
        .collect::<Result<_, _>>()?;
    for (pid, name, base, warned, apns, sandbox, paired) in rows {
        match warned {
            None if at >= base + plim - warn_secs(plim) => {
                c.execute(
                    "UPDATE phones SET idle_warned_at=?2 WHERE id=?1",
                    params![pid, at],
                )?;
                let u = until(base, Some(at), plim, at);
                if let (Some(tok), true) = (apns, paired) {
                    let body = format!(
                        "No contact for a while. Open orch before {} or this phone is removed and must be paired again.",
                        fmt_day(u)
                    );
                    out.pushes.push((sandbox, tok, json!({"aps": {"alert": {"title": name, "body": body},
                        "sound": "default"}, "type": "idle_warning", "phone": pid, "idle_until": fmt_time(u)})));
                }
                hint.extend(store::phone_workspaces(c, &pid));
                out.warned_phones.push(pid);
            }
            Some(w) if at >= until(base, Some(w), plim, at) => {
                remember_removed(c, &pid, "idle", Some(l.phone_days));
                hint.extend(remove_phone(c, &pid)?);
                out.removed_phones.push(pid);
            }
            _ => {}
        }
    }
    // workspaces
    let wlim = l.workspace_days * DAY;
    let rows: Vec<(String, i64, Option<i64>)> = c
        .prepare(
            "SELECT id,MAX(COALESCE(last_seen,0),created_at,COALESCE(linked_at,0)),idle_warned_at
             FROM workspaces WHERE unlinked_at IS NULL",
        )?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
        .collect::<Result<_, _>>()?;
    for (ws, base, warned) in rows {
        match warned {
            None if at >= base + wlim - warn_secs(wlim) => {
                c.execute(
                    "UPDATE workspaces SET idle_warned_at=?2 WHERE id=?1",
                    params![ws, at],
                )?;
                hint.extend(store::related(c, &ws));
                out.warned_workspaces.push(ws);
            }
            Some(w) if at >= until(base, Some(w), wlim, at) => {
                // the token stops working (an empty hash never matches); history, rules and name stay, so
                // the admin's New token links it again as it was
                c.execute(
                    "UPDATE workspaces SET token_hash='', unlinked_at=?2, idle_warned_at=NULL WHERE id=?1",
                    params![ws, at],
                )?;
                hint.extend(store::related(c, &ws).into_iter().filter(|x| x != &ws));
                out.unlinked_workspaces.push(ws);
            }
            _ => {}
        }
    }
    c.execute(
        "DELETE FROM removed_devices WHERE removed_at<?1",
        [at - REMEMBER_SECS],
    )?;
    if !hint.is_empty() {
        store::bump_and_hint(c, key, &hint)?;
    }
    Ok(out)
}

/// The day in plain words (UTC date), for the push text.
fn fmt_day(t: i64) -> String {
    fmt_time(t).chars().take(10).collect()
}

/// One look, then the pushes (outside the lock).
pub async fn sweep(app: &AppState, at: i64) -> Swept {
    let mut s = {
        let c = app.db.lock().unwrap();
        // ORCH-3987: old partner log lines and expired waiting partners, here and not per partner call
        if let Err(e) = crate::partners::sweep(&c) {
            tracing::warn!("partner sweep failed: {e}");
        }
        // ORCH-4140: old browser links after their grace time, ended web sessions and their browsers
        crate::webapp::sweep(&c, &app.key);
        match sweep_db(&c, &app.key, at) {
            Ok(s) => s,
            Err(e) => {
                tracing::warn!("idle sweep failed: {e}");
                return Swept::default();
            }
        }
    };
    // the hint about a removed phone or an unlinked workspace reaches a waiting inbox at once
    if !s.removed_phones.is_empty() || !s.unlinked_workspaces.is_empty() {
        app.notify.notify_waiters();
    }
    for id in &s.removed_phones {
        tracing::info!("removed device {id}: no contact within the limit");
    }
    for id in &s.unlinked_workspaces {
        tracing::info!("unlinked workspace {id}: no contact within the limit");
    }
    let pushes = std::mem::take(&mut s.pushes);
    for (sandbox, token, payload) in &pushes {
        crate::phone::send_pushes(app, vec![(*sandbox, token.clone())], payload).await;
    }
    s.pushes = pushes;
    s
}

/// Look every SWEEP_SECS (one loop for the process; started once from main).
pub fn spawn(app: AppState) {
    tokio::spawn(async move {
        loop {
            sweep(&app, now()).await;
            crate::partners::retry_notes(&app).await; // ORCH-3728
            crate::fedlinks::retry(&app).await; // ORCH-3386
            tokio::time::sleep(std::time::Duration::from_secs(SWEEP_SECS)).await;
        }
    });
}
