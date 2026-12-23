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
