use crate::{apps, db, err::ApiResult, files, util, State};

/// Removes the files and apps of a workspace whose row is already gone (ORCH-4010). `wait`: wait for a
/// running deploy of one of its apps to end (the admin delete); else such an app is left for the next sweep.
/// Safe to run again: it lists what is left each time.
pub async fn purge_workspace(st: &State, id: &str, wait: bool) -> ApiResult<()> {
    // only ever what a deleted workspace left (never a workspace that exists)
    if db::get_workspace(&st.db.lock().unwrap(), id)?.is_some() {
        return Ok(());
    }
    let fids = db::file_ids_of(&st.db.lock().unwrap(), id)?;
    for f in fids {
        files::remove(st, &f)?;
    }
    let names: Vec<String> = db::all_apps(&st.db.lock().unwrap())?
        .into_iter()
        .filter(|a| a.workspace == id)
        .map(|a| a.name)
        .collect();
    for n in names {
        // a running deploy of the app ends first (it refuses at its switch), then the app goes
        let nl = apps::name_lock(st, &n);
        let _n = if wait {
            nl.lock().await
        } else {
            let Ok(g) = nl.try_lock() else { continue };
            g
        };
        let _g = st.app_lock.lock().await;
        let ours = {
            let c = st.db.lock().unwrap();
            db::get_workspace(&c, id)?.is_none()
                && db::get_app(&c, &n)?.is_some_and(|a| a.workspace == id)
        };
        if ours {
            apps::remove(st, &n).await?;
        }
    }
    Ok(())
}

/// ORCH-4010: finishes workspace deletes that were cut off (server restart, error). Runs in the hourly sweep
/// and at start, before the apps are resumed.
pub async fn purge_orphans(st: &State) {
    let orphans = match db::orphan_workspaces(&st.db.lock().unwrap()) {
        Ok(v) => v,
        Err(e) => return tracing::warn!("leftovers of deleted workspaces cannot be listed: {e}"),
    };
    for w in orphans {
        if let Err(e) = purge_workspace(st, &w, false).await {
            tracing::warn!(workspace = %w, "leftovers of a deleted workspace not removed: {}", e.message);
        }
    }
}

/// Removes expired files and apps, and what is left of deleted workspaces, then looks the proof of own domains
/// up again where it is due. What cannot be read or deleted is logged and tried again on the next run. Runs hourly; tests call it directly.
pub async fn sweep(st: &State) {
    purge_orphans(st).await;
    let now = util::now();
    let (ids, names) = {
        let c = st.db.lock().unwrap();
        let ids = db::read_or_log("expired files", db::expired_files(&c, &now)).unwrap_or_default();
        let names: Vec<String> = db::read_or_log("expired apps", db::all_apps(&c))
            .unwrap_or_default()
            .into_iter()
            .filter(|a| a.expires_at.as_deref().is_some_and(|e| e <= now.as_str()))
            .map(|a| a.name)
            .collect();
        (ids, names)
    };
    for id in ids {
        if let Err(e) = files::remove(st, &id) {
            tracing::warn!(file = %id, "expired file not removed: {}", e.message);
        }
    }
    files::remove_leftovers(st);
    apps::finish_deletes(st).await;
    for n in names {
        // an app being deployed is left for the next sweep (the deploy may give it a new expiry)
        let nl = apps::name_lock(st, &n);
        let Ok(_n) = nl.try_lock() else { continue };
        let _g = st.app_lock.lock().await;
        // read again under the lock (ORCH-3786): its owner may have extended or redeployed it meanwhile
        let now = util::now();
        let still = db::read_or_log("an expired app", db::get_app(&st.db.lock().unwrap(), &n))
            .flatten()
            .is_some_and(|a| a.expires_at.as_deref().is_some_and(|e| e <= now.as_str()));
        if still {
            if let Err(e) = apps::remove(st, &n).await {
                tracing::warn!(app = %n, "expired app not removed: {}", e.message);
            }
        }
    }
    // last: its DNS lookups never hold up the removals above (ORCH-3687)
    crate::domains::recheck_proofs(st).await;
}

/// A file this young is left alone: its row may still be on its way.
const LEFTOVER_AFTER: std::time::Duration = std::time::Duration::from_secs(3600);

/// ORCH-5032: removes what a restart mid-work left behind, which nothing else finds: version folders of a deploy
/// that never switched (up to 500 MB each) and stored files with no row (`.part` uploads: `files::remove_parts`). Only at start, before any request is taken,
/// so no deploy or upload runs. It deletes only what the database clearly does not name:
/// - nothing at all when the database has no workspace (a new or lost one, while the folders are still there);
/// - nothing of an app whose row names a folder that is not there (an older database, or a moved apps folder);
/// - nothing of an app with data but no row (made after the backup an older database came from).
///
/// Returns how many folders and files went and their bytes.
pub async fn leftovers_at_start(st: &State, now: std::time::SystemTime) -> (usize, u64) {
    let (mut count, mut bytes) = (0, 0);
    let known: rusqlite::Result<bool> =
        st.db
            .lock()
            .unwrap()
            .query_row("SELECT EXISTS(SELECT 1 FROM workspaces)", [], |r| r.get(0));
    if !matches!(known, Ok(true)) {
        return (0, 0);
    }
    for dir in apps::leftover_folders(st) {
        let size = dir_bytes(&dir);
        apps::rm_tree(&dir).await;
        if !dir.exists() {
            count += 1;
            bytes += size;
        }
    }
    let Ok(entries) = std::fs::read_dir(st.cfg.blobs_dir()) else {
        return (count, bytes);
    };
    for entry in entries.flatten() {
        let Ok(meta) = entry.metadata() else { continue };
        let Some(name) = entry.file_name().to_str().map(str::to_string) else {
            continue;
        };
        let old = meta
            .modified()
            .ok()
            .and_then(|m| now.duration_since(m).ok())
            .is_some_and(|age| age > LEFTOVER_AFTER);
        // `f_<id>` is a stored file, `f_<id>.<random>.tmp` what an older version's cut-off replace left
        if !meta.is_file() || !name.starts_with("f_") || !old {
            continue;
        }
        let row = db::get_file(&st.db.lock().unwrap(), &name);
        if matches!(row, Ok(None)) && std::fs::remove_file(entry.path()).is_ok() {
            count += 1;
            bytes += meta.len();
        }
    }
    (count, bytes)
}

/// Bytes of the files under `dir`; links are not followed.
fn dir_bytes(dir: &std::path::Path) -> u64 {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return 0;
    };
    entries
        .flatten()
        .filter_map(|e| e.metadata().ok().map(|m| (e, m)))
        .map(|(e, m)| {
            if m.is_dir() {
                dir_bytes(&e.path())
            } else {
                m.len()
            }
        })
        .sum()
}
