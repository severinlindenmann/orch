//! Sync API, phone GPS + weather, delayed "now", comments and reactions, and the --check self-test.
use crate::util::{self, ct_eq, now_secs, safe_parts, sync_allowed};
use crate::{err, App, Res, E, Q, S};
use axum::body::Body;
use axum::extract::{Path, Query, State};
use axum::http::{header, HeaderMap, Request};
use axum::response::{IntoResponse, Response};
use axum::Json;
use http_body_util::BodyExt;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::sync::Arc;
use tokio::io::AsyncWriteExt;
use tower::ServiceExt;
use tower_http::services::ServeFile;

pub fn json(v: Value) -> Response {
    ([(header::CONTENT_TYPE, "application/json"), (header::CACHE_CONTROL, "no-store")], v.to_string()).into_response()
}

// ---------- tokens ----------

/// Bearer token from the Authorization header, or ?t= (for places that cannot set headers).
fn bearer(h: &HeaderMap, q: &std::collections::HashMap<String, String>) -> Option<String> {
    h.get(header::AUTHORIZATION).and_then(|v| v.to_str().ok()).and_then(|v| v.split_once(' ')).map(|(_, t)| t.trim().to_string()).or_else(|| q.get("t").cloned())
}

pub fn need(expected: &Option<String>, h: &HeaderMap, q: &std::collections::HashMap<String, String>) -> Result<(), E> {
    let Some(exp) = expected else { return Err(err(503, "endpoint disabled: token not configured")) };
    match bearer(h, q) {
        Some(t) if ct_eq(&t, exp) => Ok(()),
        _ => Err(err(401, "bad or missing token")),
    }
}

// ---------- sync ----------

fn walk(app: &App, dir: &std::path::Path, rel: &str, out: &mut Vec<Value>) {
    let Ok(rd) = std::fs::read_dir(dir) else { return };
    for e in rd.flatten() {
        let name = e.file_name().to_string_lossy().to_string();
        if name.starts_with('.') {
            continue; // temp files and hidden files are not content
        }
        let rp = if rel.is_empty() { name.clone() } else { format!("{rel}/{name}") };
        let Ok(m) = e.metadata() else { continue };
        if m.is_dir() {
            walk(app, &e.path(), &rp, out);
        } else if m.is_file() {
            let mtime = m.modified().ok().and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok()).map(|d| d.as_nanos() as u64).unwrap_or(0);
            let cached = app.sha.lock().unwrap().get(&rp).filter(|c| c.0 == mtime && c.1 == m.len()).map(|c| c.2.clone());
            let sha = cached.unwrap_or_else(|| {
                let mut h = Sha256::new();
                if let Ok(mut f) = std::fs::File::open(e.path()) {
                    let _ = std::io::copy(&mut f, &mut h);
                }
                let s = hex::encode(h.finalize());
                app.sha.lock().unwrap().insert(rp.clone(), (mtime, m.len(), s.clone()));
                s
            });
            out.push(json!({"path": rp, "sha256": sha, "size": m.len(), "mtime": mtime / 1_000_000_000}));
        }
    }
}

pub async fn manifest(State(app): S, headers: HeaderMap, Query(q): Q) -> Res {
    need(&app.sync_token, &headers, &q)?;
    let a = app.clone();
    let files = tokio::task::spawn_blocking(move || {
        let mut out = vec![];
        for root in ["trips", "gps", "weather", "figures"] {
            walk(&a, &a.content.join(root), root, &mut out);
        }
        for f in ["config.json", "guests.json"] {
            if let Ok(m) = std::fs::metadata(a.content.join(f)) {
                walk_one(&a, f, &m, &mut out);
            }
        }
        out.sort_by(|x, y| x["path"].as_str().cmp(&y["path"].as_str()));
        out
    }).await.map_err(|_| err(500, "join"))?;
    Ok(json(json!({"files": files})))
}

fn walk_one(app: &App, rel: &str, m: &std::fs::Metadata, out: &mut Vec<Value>) {
    let b = std::fs::read(app.content.join(rel)).unwrap_or_default();
    let mtime = m.modified().ok().and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok()).map(|d| d.as_secs()).unwrap_or(0);
    out.push(json!({"path": rel, "sha256": util::sha_hex(&b), "size": m.len(), "mtime": mtime}));
}

fn sync_path(app: &App, p: &str) -> Result<(std::path::PathBuf, Vec<String>), E> {
    let parts = safe_parts(p).ok_or_else(|| err(400, "bad path"))?;
    if !sync_allowed(&parts) {
        return Err(err(403, "path outside trips/, gps/, weather/, figures/, config.json"));
    }
    let mut pb = app.content.clone();
    for c in &parts {
        pb.push(c);
    }
    Ok((pb, parts.iter().map(|s| s.to_string()).collect()))
}

pub async fn sync_get(State(app): S, Path(p): Path<String>, headers: HeaderMap, Query(q): Q) -> Res {
    need(&app.sync_token, &headers, &q)?;
    let (pb, _) = sync_path(&app, &p)?;
    if !pb.is_file() {
        return Err(err(404, "no such file"));
    }
    let mut req = Request::new(Body::empty());
    *req.headers_mut() = headers;
    Ok(ServeFile::new(pb).oneshot(req).await.map_err(|_| err(500, "serve"))?.into_response())
}

fn is_video(name: &str) -> bool {
    let n = name.to_lowercase();
    [".mp4", ".mov", ".m4v", ".webm"].iter().any(|e| n.ends_with(e))
}

pub async fn sync_put(State(app): S, Path(p): Path<String>, headers: HeaderMap, Query(q): Query<std::collections::HashMap<String, String>>, body: Body) -> Res {
    need(&app.sync_token, &headers, &q)?;
    let (pb, parts) = sync_path(&app, &p)?;
    let name = parts.last().unwrap().clone();
    let limit = if is_video(&name) { app.max_video } else { app.max_file };
    if headers.get(header::CONTENT_LENGTH).and_then(|v| v.to_str().ok()).and_then(|v| v.parse::<u64>().ok()).map(|n| n > limit).unwrap_or(false) {
        return Err(err(413, &format!("file over {} MB", limit >> 20)));
    }
    if pb.is_dir() {
        return Err(err(409, "is a directory"));
    }
    let mergeable = (parts[0] == "gps" && name.ends_with(".jsonl")) || (parts[0] == "weather" && (name.ends_with(".jsonl") || name == "now.json"));
    let mut body = body;
    if mergeable {
        // small files: collect in memory, merge with what the server has (the phone may have appended meanwhile)
        let mut buf: Vec<u8> = vec![];
        while let Some(f) = body.frame().await {
            if let Ok(d) = f.map_err(|_| err(400, "body read failed"))?.into_data() {
                buf.extend_from_slice(&d);
                if buf.len() as u64 > limit {
                    return Err(err(413, "too large"));
                }
            }
        }
        let incoming = String::from_utf8(buf).map_err(|_| err(400, "not utf-8"))?;
        let _g = app.write_lock.lock().await;
        let existing = std::fs::read_to_string(&pb).unwrap_or_default();
        let (merged, added) = if name == "now.json" { (merge_now(&existing, &incoming), 0) } else { util::merge_jsonl(&existing, &incoming) };
        util::atomic_write(&pb, merged.as_bytes()).map_err(|e| err(500, &format!("write failed: {e}")))?;
        return Ok(json(json!({"path": p, "merged": true, "added": added, "size": merged.len(), "sha256": util::sha_hex(merged.as_bytes())})));
    }
    let dir = pb.parent().unwrap();
    tokio::fs::create_dir_all(dir).await.map_err(|e| err(500, &format!("mkdir: {e}")))?;
    let tmp = util::tmp_path(dir);
    let mut f = tokio::fs::File::create(&tmp).await.map_err(|e| err(500, &format!("create: {e}")))?;
    let mut hasher = Sha256::new();
    let mut size = 0u64;
    let mut fail: Option<E> = None;
    while let Some(fr) = body.frame().await {
        match fr {
            Ok(fr) => {
                if let Ok(d) = fr.into_data() {
                    size += d.len() as u64;
                    if size > limit {
                        fail = Some(err(413, &format!("file over {} MB", limit >> 20)));
                        break;
                    }
                    hasher.update(&d);
                    if let Err(e) = f.write_all(&d).await {
                        fail = Some(err(500, &format!("write: {e}")));
                        break;
                    }
                }
            }
            Err(_) => {
                fail = Some(err(400, "upload interrupted"));
                break;
            }
        }
    }
    let sha = hex::encode(hasher.finalize());
    if fail.is_none() {
        if let Some(want) = headers.get("x-sha256").and_then(|v| v.to_str().ok()) {
            if !want.eq_ignore_ascii_case(&sha) {
                fail = Some(err(422, "sha256 mismatch"));
            }
        }
    }
    if let Some(e) = fail {
        drop(f);
        let _ = tokio::fs::remove_file(&tmp).await;
        return Err(e);
    }
    f.flush().await.ok();
    drop(f);
    tokio::fs::rename(&tmp, &pb).await.map_err(|e| err(500, &format!("rename: {e}")))?;
    Ok(json(json!({"path": p, "size": size, "sha256": sha})))
}

fn merge_now(existing: &str, incoming: &str) -> String {
    let t = |s: &str| serde_json::from_str::<Value>(s).ok().and_then(|v| v["t"].as_i64());
    match (t(existing), t(incoming)) {
        (Some(a), Some(b)) if a >= b => existing.to_string(),
        (_, Some(_)) => incoming.to_string(),
        (Some(_), None) => existing.to_string(),
        _ => incoming.to_string(),
    }
}

pub async fn sync_delete(State(app): S, Path(p): Path<String>, headers: HeaderMap, Query(q): Q) -> Res {
    need(&app.sync_token, &headers, &q)?;
    let (pb, _) = sync_path(&app, &p)?;
    let _g = app.write_lock.lock().await;
    if !pb.is_file() {
        return Err(err(404, "no such file"));
    }
    tokio::fs::remove_file(&pb).await.map_err(|e| err(500, &format!("delete: {e}")))?;
    // drop now-empty parent folders (never the roots)
    let mut d = pb.parent().map(|p| p.to_path_buf());
    while let Some(dir) = d {
        if dir == app.content || dir.parent() == Some(&app.content) || std::fs::remove_dir(&dir).is_err() {
            break;
        }
        d = dir.parent().map(|p| p.to_path_buf());
    }
    Ok(json(json!({"path": p, "deleted": true})))
}

// ---------- phone GPS, weather, delayed now ----------

pub async fn gps_post(State(app): S, headers: HeaderMap, Query(q): Q, Json(b): Json<Value>) -> Res {
    need(&app.gps_token, &headers, &q)?;
    let fixes = b.as_array().or_else(|| b["fixes"].as_array()).ok_or_else(|| err(400, "body must be [[t,lat,lon,mode?,alt?],...] or {fixes:[...]}"))?;
    if fixes.len() > 20000 {
        return Err(err(413, "too many fixes"));
    }
    let now = now_secs();
    let mut by_month: std::collections::BTreeMap<String, String> = Default::default();
    let mut newest: Option<(i64, f64, f64)> = None;
    let mut bad = 0;
    for f in fixes {
        let ok = (|| {
            let a = f.as_array()?;
            let (t, lat, lon) = (a.first()?.as_f64()? as i64, a.get(1)?.as_f64()?, a.get(2)?.as_f64()?);
            if !(1_000_000_000..=now + 86400).contains(&t) || !(-90.0..=90.0).contains(&lat) || !(-180.0..=180.0).contains(&lon) {
                return None;
            }
            let mut line = vec![json!(t), json!(lat), json!(lon)];
            let mode = a.get(3).filter(|m| m.is_string());
            let alt = a.get(4).filter(|v| v.is_number());
            if mode.is_some() || alt.is_some() {
                line.push(mode.cloned().unwrap_or(Value::Null));
            }
            if let Some(v) = alt {
                line.push(v.clone());
            }
            Some((t, lat, lon, Value::Array(line)))
        })();
        match ok {
            Some((t, lat, lon, line)) => {
                let e = by_month.entry(util::year_month(t)).or_default();
                e.push_str(&line.to_string());
                e.push('\n');
                if newest.map(|n| t > n.0).unwrap_or(true) {
                    newest = Some((t, lat, lon));
                }
            }
            None => bad += 1,
        }
    }
    let mut added = 0;
    {
        let _g = app.write_lock.lock().await;
        for (month, text) in by_month {
            let p = app.content.join("gps").join(format!("{month}.jsonl"));
            let existing = std::fs::read_to_string(&p).unwrap_or_default();
            let (merged, n) = util::merge_jsonl(&existing, &text);
            if n > 0 {
                util::atomic_write(&p, merged.as_bytes()).map_err(|e| err(500, &format!("write: {e}")))?;
            }
            added += n;
        }
    }
    if let Some((t, lat, lon)) = newest {
        let a = app.clone();
        tokio::spawn(async move { weather_update(a, t, lat, lon).await });
    }
    Ok(json(json!({"accepted": fixes.len() - bad, "rejected": bad, "added": added})))
}

async fn weather_update(app: Arc<App>, t: i64, lat: f64, lon: f64) {
    let now_path = app.content.join("weather").join("now.json");
    if let Some(old) = std::fs::read_to_string(&now_path).ok().and_then(|s| serde_json::from_str::<Value>(&s).ok()) {
        if old["t"].as_i64().unwrap_or(0) >= t || now_secs() - old["fetched"].as_i64().unwrap_or(0) < app.weather_min_secs {
            return; // not newer than what we have, or fetched recently
        }
    }
    let url = app.weather_url.replace("{lat}", &format!("{lat:.3}")).replace("{lon}", &format!("{lon:.3}"));
    let got = tokio::task::spawn_blocking(move || {
        ureq::AgentBuilder::new().timeout(std::time::Duration::from_secs(8)).build().get(&url).call().map_err(|e| e.to_string())?.into_json::<Value>().map_err(|e| e.to_string())
    }).await;
    let cur = match got {
        Ok(Ok(v)) if v["current"].is_object() => v["current"].clone(),
        Ok(Err(e)) => return eprintln!("weather fetch failed: {e}"),
        _ => return eprintln!("weather fetch: unexpected answer"),
    };
    let w = json!({"t": t, "lat": lat, "lon": lon, "temp": cur["temperature_2m"], "code": cur["weather_code"], "wind": cur["wind_speed_10m"], "day": cur["is_day"], "fetched": now_secs()});
    let _g = app.write_lock.lock().await;
    // month log first, then now.json: whoever sees now.json also finds the point in the log
    let mp = app.content.join("weather").join(format!("{}.jsonl", util::year_month(t)));
    let (merged, _) = util::merge_jsonl(&std::fs::read_to_string(&mp).unwrap_or_default(), &json!({"t": t, "lat": lat, "lon": lon, "temp": w["temp"], "code": w["code"], "wind": w["wind"]}).to_string());
    if let Err(e) = util::atomic_write(&mp, merged.as_bytes()) {
        return eprintln!("weather log write failed: {e}");
    }
    if let Err(e) = util::atomic_write(&now_path, w.to_string().as_bytes()) {
        eprintln!("weather/now.json write failed: {e}");
    }
}

fn haversine_m(a: (f64, f64), b: (f64, f64)) -> f64 {
    let r = 6_371_000.0;
    let (p1, p2) = (a.0.to_radians(), b.0.to_radians());
    let (dp, dl) = ((b.0 - a.0).to_radians(), (b.1 - a.1).to_radians());
    let h = (dp / 2.0).sin().powi(2) + p1.cos() * p2.cos() * (dl / 2.0).sin().powi(2);
    2.0 * r * h.sqrt().asin()
}

fn jsonl_values(p: &std::path::Path) -> Vec<Value> {
    std::fs::read_to_string(p).map(|s| s.lines().filter_map(|l| serde_json::from_str(l).ok()).collect()).unwrap_or_default()
}

/// Newest fix with t <= cutoff, looking at month files newest first.
pub fn fix_before(content: &std::path::Path, cutoff: i64) -> Option<(i64, f64, f64)> {
    let mut names: Vec<String> = std::fs::read_dir(content.join("gps")).ok()?.flatten().filter_map(|e| e.file_name().into_string().ok()).filter(|n| n.ends_with(".jsonl")).collect();
    names.sort();
    for n in names.iter().rev() {
        let best = jsonl_values(&content.join("gps").join(n)).iter().filter_map(|v| Some((v[0].as_f64()? as i64, v[1].as_f64()?, v[2].as_f64()?))).filter(|f| f.0 <= cutoff).max_by_key(|f| f.0);
        if best.is_some() {
            return best;
        }
    }
    None
}

pub async fn now(State(app): S, headers: HeaderMap, Query(q): Q) -> Res {
    crate::auth::need_reader(&app, &headers, &q)?;
    let cfg = app.config();
    let live = &cfg["live"];
    if live["enabled"] == json!(false) {
        return Ok(json(json!({"enabled": false})));
    }
    let delay_h = live["delayHours"].as_f64().unwrap_or(6.0);
    let cutoff = now_secs() - (delay_h * 3600.0) as i64;
    let Some((t, lat, lon)) = fix_before(&app.content, cutoff) else { return Ok(json(json!({"enabled": true, "delayHours": delay_h, "position": null}))) };
    for z in live["hideAround"].as_array().into_iter().flatten() {
        if let (Some(a), Some(b), Some(r)) = (z["lat"].as_f64(), z["lon"].as_f64(), z["radiusM"].as_f64()) {
            if haversine_m((lat, lon), (a, b)) <= r {
                return Ok(json(json!({"enabled": true, "delayHours": delay_h, "position": null, "hidden": true})));
            }
        }
    }
    let step = if live["precision"] == json!("exact") { 0.0 } else { 0.02 }; // ~2 km grid
    let snap = |x: f64| if step == 0.0 { x } else { ((x / step).round() * step * 1e4).round() / 1e4 };
    // weather logged at or before the delayed time, never the live one
    let mut weather = Value::Null;
    for ym in [util::year_month(t), util::year_month(t - 31 * 86400)] {
        let w = jsonl_values(&app.content.join("weather").join(format!("{ym}.jsonl"))).into_iter().filter(|w| w["t"].as_i64().map(|x| x <= cutoff).unwrap_or(false)).max_by_key(|w| w["t"].as_i64());
        if let Some(w) = w {
            if cutoff - w["t"].as_i64().unwrap() < 24 * 3600 {
                weather = json!({"t": w["t"], "temp": w["temp"], "code": w["code"], "wind": w["wind"]});
            }
            break;
        }
    }
    Ok(json(json!({"enabled": true, "delayHours": delay_h, "t": t, "lat": snap(lat), "lon": snap(lon), "weather": weather})))
}

// ---------- comments and reactions (SQLite) ----------

/// The trip exists and has a published entry with this id.
fn td_valid(app: &Arc<App>, trip: &str, day: &str) -> bool {
    if !crate::util::safe_name(trip) || !crate::util::safe_name(day) {
        return false;
    }
    app.trip(trip).map(|t| t.day_ids.contains(day)).unwrap_or(false)
}

fn feature_on(app: &App, k: &str) -> Result<(), E> {
    if app.config()["guest"][k] == json!(false) {
        return Err(err(403, &format!("{k} are turned off")));
    }
    Ok(())
}

/// GET api/comments?trip=<id>[&day=<entry id>] (reader): oldest first.
pub async fn comments_get(State(app): S, headers: HeaderMap, Query(q): Q) -> Res {
    let me = crate::auth::need_reader(&app, &headers, &q)?;
    let trip = q.get("trip").ok_or_else(|| err(400, "trip required"))?;
    let day = q.get("day").cloned().unwrap_or_default();
    let db = app.db.lock().unwrap();
    let mut st = db.prepare("SELECT id, day, name, text, ts, reader_id FROM comments WHERE trip=?1 AND (?2='' OR day=?2) ORDER BY ts, id LIMIT 2000").map_err(|e| err(500, &e.to_string()))?;
    let rows: Vec<Value> = st
        .query_map([trip, &day], |r| Ok(json!({"id": r.get::<_, i64>(0)?, "day": r.get::<_, String>(1)?, "name": r.get::<_, String>(2)?, "text": r.get::<_, String>(3)?, "ts": r.get::<_, i64>(4)?, "mine": r.get::<_, i64>(5)? == me.id})))
        .map_err(|e| err(500, &e.to_string()))?
        .flatten()
        .collect();
    Ok(json(Value::Array(rows)))
}

/// POST api/comments {trip, day, text} (reader). The name is the reader's own.
pub async fn comments_post(State(app): S, headers: HeaderMap, Query(q): Q, Json(b): Json<Value>) -> Res {
    let me = crate::auth::need_reader(&app, &headers, &q)?;
    feature_on(&app, "comments")?;
    let (trip, day) = (b["trip"].as_str().unwrap_or("").to_string(), b["day"].as_str().unwrap_or("").to_string());
    let text = b["text"].as_str().unwrap_or("").trim().to_string();
    if text.is_empty() || text.chars().count() > 2000 {
        return Err(err(400, "text must be 1..2000 characters"));
    }
    let a = app.clone();
    let ok = tokio::task::spawn_blocking(move || td_valid(&a, &trip, &day).then_some((trip, day))).await.map_err(|_| err(500, "join"))?;
    let (trip, day) = ok.ok_or_else(|| err(404, "no such trip or day"))?;
    let ts = now_secs();
    let db = app.db.lock().unwrap();
    db.execute("INSERT INTO comments(trip, day, reader_id, name, text, ts) VALUES (?1,?2,?3,?4,?5,?6)", rusqlite::params![trip, day, me.id, me.name, text, ts]).map_err(|e| err(500, &e.to_string()))?;
    Ok(json(json!({"id": db.last_insert_rowid(), "day": day, "name": me.name, "text": text, "ts": ts, "mine": true})))
}

/// DELETE api/comments/<id>: the author (reader session) or the owner (sync token).
pub async fn comments_delete(State(app): S, Path(id): Path<i64>, headers: HeaderMap, Query(q): Q) -> Res {
    let owner = need(&app.sync_token, &headers, &q).is_ok();
    let me = if owner { None } else { Some(crate::auth::need_reader(&app, &headers, &q)?) };
    let db = app.db.lock().unwrap();
    let n = match me {
        None => db.execute("DELETE FROM comments WHERE id=?1", [id]),
        Some(r) => db.execute("DELETE FROM comments WHERE id=?1 AND reader_id=?2", [id, r.id]),
    }
    .map_err(|e| err(500, &e.to_string()))?;
    if n == 0 {
        return Err(err(404, "no such comment"));
    }
    Ok(json(json!({"id": id, "deleted": true})))
}

/// POST api/react {trip, day, kind:"heart"} (reader): toggles the reader's heart.
pub async fn react(State(app): S, headers: HeaderMap, Query(q): Q, Json(b): Json<Value>) -> Res {
    let me = crate::auth::need_reader(&app, &headers, &q)?;
    feature_on(&app, "reactions")?;
    let (trip, day) = (b["trip"].as_str().unwrap_or("").to_string(), b["day"].as_str().unwrap_or("").to_string());
    let kind = b["kind"].as_str().unwrap_or("heart").to_string();
    if kind != "heart" {
        return Err(err(400, "unknown reaction"));
    }
    let a = app.clone();
    let ok = tokio::task::spawn_blocking(move || td_valid(&a, &trip, &day).then_some((trip, day))).await.map_err(|_| err(500, "join"))?;
    let (trip, day) = ok.ok_or_else(|| err(404, "no such trip or day"))?;
    let db = app.db.lock().unwrap();
    let removed = db.execute("DELETE FROM reactions WHERE trip=?1 AND day=?2 AND reader_id=?3 AND kind=?4", rusqlite::params![trip, day, me.id, kind]).map_err(|e| err(500, &e.to_string()))?;
    if removed == 0 {
        db.execute("INSERT INTO reactions(trip, day, reader_id, kind, ts) VALUES (?1,?2,?3,?4,?5)", rusqlite::params![trip, day, me.id, kind, now_secs()]).map_err(|e| err(500, &e.to_string()))?;
    }
    let n: i64 = db.query_row("SELECT COUNT(*) FROM reactions WHERE trip=?1 AND day=?2 AND kind=?3", rusqlite::params![trip, day, kind], |r| r.get(0)).unwrap_or(0);
    Ok(json(json!({"day": day, "heart": n, "mine": removed == 0})))
}

/// GET api/reactions?trip=<id> (reader): {"<day>": {"heart": n, "mine": bool}}
pub async fn reactions_get(State(app): S, headers: HeaderMap, Query(q): Q) -> Res {
    let me = crate::auth::need_reader(&app, &headers, &q)?;
    let trip = q.get("trip").ok_or_else(|| err(400, "trip required"))?;
    let db = app.db.lock().unwrap();
    let mut st = db.prepare("SELECT day, COUNT(*), SUM(reader_id=?2) FROM reactions WHERE trip=?1 AND kind='heart' GROUP BY day").map_err(|e| err(500, &e.to_string()))?;
    let mut out = serde_json::Map::new();
    for r in st.query_map(rusqlite::params![trip, me.id], |r| Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?, r.get::<_, i64>(2)?))).map_err(|e| err(500, &e.to_string()))?.flatten() {
        out.insert(r.0, json!({"heart": r.1, "mine": r.2 > 0}));
    }
    Ok(json(Value::Object(out)))
}

/// GET api/sync/inbox[?since=<ts>] (sync token): comments and reactions for the laptop's read-only copy.
pub async fn inbox(State(app): S, headers: HeaderMap, Query(q): Q) -> Res {
    need(&app.sync_token, &headers, &q)?;
    let since: i64 = q.get("since").and_then(|s| s.parse().ok()).unwrap_or(0);
    let db = app.db.lock().unwrap();
    let mut st = db.prepare("SELECT id, trip, day, name, text, ts FROM comments WHERE ts >= ?1 ORDER BY ts, id").map_err(|e| err(500, &e.to_string()))?;
    let comments: Vec<Value> = st
        .query_map([since], |r| Ok(json!({"id": r.get::<_, i64>(0)?, "trip": r.get::<_, String>(1)?, "day": r.get::<_, String>(2)?, "name": r.get::<_, String>(3)?, "text": r.get::<_, String>(4)?, "ts": r.get::<_, i64>(5)?})))
        .map_err(|e| err(500, &e.to_string()))?
        .flatten()
        .collect();
    let mut st = db.prepare("SELECT x.trip, x.day, x.kind, r.name, x.ts FROM reactions x LEFT JOIN readers r ON r.id = x.reader_id WHERE x.ts >= ?1 ORDER BY x.ts").map_err(|e| err(500, &e.to_string()))?;
    let reactions: Vec<Value> = st
        .query_map([since], |r| Ok(json!({"trip": r.get::<_, String>(0)?, "day": r.get::<_, String>(1)?, "kind": r.get::<_, String>(2)?, "name": r.get::<_, Option<String>>(3)?, "ts": r.get::<_, i64>(4)?})))
        .map_err(|e| err(500, &e.to_string()))?
        .flatten()
        .collect();
    Ok(json(json!({"comments": comments, "reactions": reactions, "now": now_secs()})))
}

// ---------- --check ----------

pub fn self_check() -> Result<usize, String> {
    let mut n = 0usize;
    macro_rules! ok {
        ($c:expr, $m:expr) => {{
            n += 1;
            if !($c) {
                return Err($m.to_string());
            }
        }};
    }
    // merge rule
    let (m, added) = util::merge_jsonl("[1,1.0,2.0]\n[3,1.0,2.0]\n", "[2,5.0,6.0]\n[3,1.0,2.0,\"car\"]\nnot json\n[1,9.0,9.0]\n");
    ok!(m == "[1,1.0,2.0]\n[2,5.0,6.0]\n[3,1.0,2.0,\"car\"]\n", format!("merge result {m:?}"));
    ok!(added == 1, "merge added count");
    ok!(util::merge_jsonl(&m, &m).0 == m, "merge idempotent");
    // paths
    ok!(safe_parts("trips/a/trip.json").is_some(), "good path");
    ok!(safe_parts("trips/../x").is_none() && safe_parts("/etc/passwd").is_none() && safe_parts("trips//x").is_none() && safe_parts("trips/.tmp-1").is_none(), "bad paths refused");
    ok!(sync_allowed(&["trips", "a"]) && sync_allowed(&["config.json"]) && !sync_allowed(&["mini.sqlite"]) && !sync_allowed(&["config.json", "x"]) && !sync_allowed(&["cache", "x"]), "allow list");
    ok!(util::year_month(1_782_000_000) == "2026-06", format!("year_month {}", util::year_month(1_782_000_000)));
    ok!(ct_eq("abc", "abc") && !ct_eq("abc", "abd") && !ct_eq("abc", "abcd"), "ct_eq");
    // session tokens
    let sec = b"secret";
    let t = crate::auth::sign_session(sec, "abc", now_secs() + 60);
    ok!(crate::auth::verify_session(sec, &t).map(|x| x.0).as_deref() == Some("abc"), "session token verifies");
    ok!(crate::auth::verify_session(b"other", &t).is_none(), "wrong secret refused");
    ok!(crate::auth::verify_session(sec, &t.replace("s1.abc", "s1.abd")).is_none(), "tampered refused");
    // image resize
    let mut buf = vec![];
    let img = image::RgbImage::from_fn(1400, 1000, |x, y| image::Rgb([(x / 6) as u8, (y / 4) as u8, 90]));
    image::codecs::jpeg::JpegEncoder::new_with_quality(&mut buf, 85).encode(img.as_raw(), 1400, 1000, image::ExtendedColorType::Rgb8).map_err(|e| e.to_string())?;
    let out = crate::media::resize_jpeg(&buf, 640)?;
    let dec = image::load_from_memory(&out).map_err(|e| e.to_string())?;
    ok!(dec.width() == 640 && dec.height() == 457, format!("resize {}x{}", dec.width(), dec.height()));
    ok!(image::load_from_memory(&crate::media::resize_jpeg(&buf, 2000)?).map_err(|e| e.to_string())?.width() == 1400, "never upscales");
    // folder -> JSON, sqlite, on a scratch dir (skipped quietly when nothing is writable)
    let base = std::env::var("DATA_DIR").map(std::path::PathBuf::from).unwrap_or_else(|_| std::env::temp_dir());
    let dir = base.join(format!(".check-{}", std::process::id()));
    if std::fs::create_dir_all(dir.join("content/trips/t1/entries")).is_ok() {
        let w = |p: &str, s: &str| std::fs::write(dir.join(p), s).unwrap();
        w("content/config.json", r#"{"title":"T","visibility":"guest"}"#);
        w("content/trips/t1/trip.json", r#"{"id":"t1","title":"Trip","dates":{"from":"2026-01-01","to":"2026-01-02"},"visibility":"public","costs":{"budget":{"total":100,"currency":"CHF"}}}"#);
        w("content/trips/t1/entries/2026-01-01-a.json", r#"{"title":"A","date":"2026-01-01","coordinates":{"lat":1.0,"lng":2.0},"costs":[{"amount":12.5,"currency":"CHF"}],"status":"published"}"#);
        w("content/trips/t1/entries/2026-01-02-b.json", r#"{"title":"B","date":"2026-01-02","visibility":"guest","status":"published"}"#);
        let db = rusqlite::Connection::open_in_memory().map_err(|e| e.to_string())?;
        let app = App::with_db(dir.clone(), "web".into(), dir.join("content"), dir.join("cache"), db, crate::Settings::default(), crate::mail::Mailer::Log)?;
        let t = app.trip("t1").ok_or("trip did not build")?;
        let g: Value = serde_json::from_str(&t.guest_json).map_err(|e| e.to_string())?;
        let p: Value = serde_json::from_str(t.public_json.as_ref().ok_or("no public view")?).map_err(|e| e.to_string())?;
        ok!(g["entries"].as_array().unwrap().len() == 2 && g["costTotalCHF"] == json!(12.5), "guest view");
        ok!(p["entries"].as_array().unwrap().len() == 1 && p.get("costTotalCHF").is_none() && p["entries"][0].get("costs").is_none(), "public view hides guest day and costs");
        w("content/trips/t1/entries/2026-01-03-c.json", r#"{"title":"C","date":"2026-01-03","status":"published"}"#);
        ok!(serde_json::from_str::<Value>(&app.trip("t1").unwrap().guest_json).unwrap()["entries"].as_array().unwrap().len() == 3, "cache invalidates on file change");
        ok!(app.index().1.contains("\"t1\""), "index lists public trip");
        let _ = std::fs::remove_dir_all(&dir);
    } else {
        eprintln!("check: no writable scratch dir, folder tests skipped");
    }
    let db = rusqlite::Connection::open_in_memory().map_err(|e| e.to_string())?;
    db.execute_batch("CREATE TABLE x(a); INSERT INTO x VALUES (1);").map_err(|e| e.to_string())?;
    ok!(db.query_row("SELECT a FROM x", [], |r| r.get::<_, i64>(0)).map_err(|e| e.to_string())? == 1, "sqlite");
    Ok(n)
}
