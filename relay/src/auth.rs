use crate::error::*;
use crate::state::App;
use crate::store;
use crate::util::*;
use axum::http::HeaderMap;
use rusqlite::{Connection, OptionalExtension};

pub fn bearer(h: &HeaderMap) -> Option<&str> {
    h.get("authorization")?
        .to_str()
        .ok()?
        .strip_prefix("Bearer ")
}

fn header<'a>(h: &'a HeaderMap, k: &str) -> Option<&'a str> {
    h.get(k)?.to_str().ok()
}

/// The orch version a workspace or the phone app says it runs (`X-Orch-Version`, e.g. "33" or
/// "develop b2f532fb"), shown on the admin page. Only plain printable text up to 60 characters; anything
/// else counts as not sent, so a call never fails over it.
pub fn client_version(h: &HeaderMap) -> Option<String> {
    let v = header(h, "x-orch-version")?.trim();
    let ok = !v.is_empty() && v.len() <= 60 && v.bytes().all(|b| (0x20..0x7f).contains(&b));
    ok.then(|| v.to_string())
}

/// A workspace's `last_seen` is written at most once in this many seconds (ORCH-5031). It stays well under
/// `store::ONLINE_SECS`, so "online" reads the same.
pub const SEEN_EVERY_SECS: i64 = 60;

/// Workspace id of an authenticated workspace call (also marks it online).
///
/// ORCH-5031: the mark is written only when it says something new: the last one is `SEEN_EVERY_SECS` old, an
/// idle warning has to go, or the version or the local port changed. A waiting inbox call checks the token on
/// every wake-up, and one stored message wakes every waiting workspace: without this, each one wrote a row.
pub fn workspace(c: &Connection, h: &HeaderMap) -> Res<String> {
    let (id, tok) = (header(h, "x-orch-workspace"), bearer(h));
    let (Some(id), Some(tok)) = (id, tok) else {
        return Err(unauthorized());
    };
    let hash: Option<String> = c
        .query_row("SELECT token_hash FROM workspaces WHERE id=?1", [id], |r| {
            r.get(0)
        })
        .optional()?;
    match hash {
        Some(hh) if ct_eq(&hh, &token_hash(tok)) => {
            crate::idle::note_contact(c, "workspaces", id);
            c.execute(
                "UPDATE workspaces SET last_seen=?2, idle_warned_at=NULL, orch_version=COALESCE(?3, orch_version),
                 local_port=COALESCE(?4, local_port)
                 WHERE id=?1 AND (last_seen IS NULL OR last_seen<=?2-?5 OR last_seen>?2 OR idle_warned_at IS NOT NULL
                   OR (?3 IS NOT NULL AND orch_version IS NOT ?3) OR (?4 IS NOT NULL AND local_port IS NOT ?4))",
                rusqlite::params![
                    id,
                    now(),
                    client_version(h),
                    crate::places::local_port(h),
                    SEEN_EVERY_SECS
                ],
            )?;
            Ok(id.to_string())
        }
        _ if crate::idle::unlinked_caller(c, id, tok) => Err(unlinked()),
        _ => Err(unauthorized()),
    }
}

/// (phone id, name, workspaces it may reach) of an authenticated phone call.
pub fn phone(c: &Connection, h: &HeaderMap) -> Res<(String, String, Vec<String>)> {
    // A browser signed in to the web app: the session layer checked its cookie (and the proof of a write).
    if let Some(id) = crate::webapp::vouched_device(h) {
        let name: Option<String> = c
            .query_row(
                "SELECT name FROM phones WHERE id=?1 AND kind='web'",
                [&id],
                |r| r.get(0),
            )
            .optional()?;
        let Some(name) = name else {
            return Err(unauthorized());
        };
        crate::idle::note_contact(c, "phones", &id);
        c.execute(
            "UPDATE phones SET last_seen=?2, idle_warned_at=NULL WHERE id=?1",
            rusqlite::params![id, now()],
        )?;
        let ws = crate::webapp::reach_of(c, &id)?.unwrap_or_default();
        return Ok((id, name, ws));
    }
    let (Some(id), Some(tok)) = (header(h, "x-orch-phone"), bearer(h)) else {
        return Err(unauthorized());
    };
    let row: Option<(Option<String>, String, String, String)> = c
        .query_row(
            "SELECT token_hash,name,workspaces,kind FROM phones WHERE id=?1",
            [id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
        )
        .optional()?;
    match row {
        // a web device has no token: only its session gets in
        // a Mac (`computer`, ORCH-4450) never uses the phone routes: no feed, no chats, no answers
        Some((Some(hh), name, ws, kind))
            if kind != "web" && kind != "computer" && ct_eq(&hh, &token_hash(tok)) =>
        {
            // an old browser link stops at the end of its grace time (ORCH-4140)
            if kind == "browser" && crate::webapp::old_links_ended(c) {
                return Err(gone(
                    "This browser link has stopped. Sign in with your relay account on this relay's /app page instead.",
                ));
            }
            crate::idle::note_contact(c, "phones", id);
            c.execute(
                "UPDATE phones SET last_seen=?2, idle_warned_at=NULL, orch_version=COALESCE(?3, orch_version) WHERE id=?1",
                rusqlite::params![id, now(), client_version(h)],
            )?;
            let ws = match crate::webapp::reach_of(c, id)? {
                Some(reach) => reach,
                None => store::parse_ws_list(&ws),
            };
            Ok((id.to_string(), name, ws))
        }
        _ => Err(unauthorized()),
    }
}

pub fn admin(app: &App, h: &HeaderMap) -> Res<()> {
    // Only the X-Orch-Admin header (a custom header cannot be sent cross-site, so no CSRF via cookies).
    match header(h, "x-orch-admin") {
        Some(t) if ct_eq(t, &app.cfg.admin_token) => Ok(()),
        _ => Err(unauthorized()),
    }
}
