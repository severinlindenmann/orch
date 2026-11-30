//! Folder format -> JSON. Port of build_data.py, run at request time and cached by file mtimes.
//! content/trips/<id>/{trip.json, entries/*.json, media/<day>/<file>, track.json}, content/config.json
use serde_json::{json, Map, Value};
use std::collections::hash_map::DefaultHasher;
use std::collections::HashSet;
use std::hash::{Hash, Hasher};
use std::path::Path;

pub struct TripData {
    pub stamp: u64,
    pub guest_json: String,
    pub public_json: Option<String>,
    pub index_guest: Value,
    pub index_public: Option<Value>,
    /// "trip/day/file" of media a public visitor may see.
    pub public_media: HashSet<String>,
    /// ids of published entries (what comments and reactions may point at).
    pub day_ids: HashSet<String>,
}

fn read_json(p: &Path) -> Option<Value> {
    serde_json::from_slice(&std::fs::read(p).ok()?).ok()
}

fn file_sig(p: &Path, h: &mut DefaultHasher) {
    match std::fs::metadata(p) {
        Ok(m) => {
            p.file_name().hash(h);
            m.len().hash(h);
            m.modified().ok().and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok()).map(|d| d.as_nanos()).hash(h);
        }
        Err(_) => 0u8.hash(h),
    }
}

/// Cheap change detector: size+mtime of trip.json, track.json, every entry file, plus the config stamp.
pub fn trip_stamp(dir: &Path, cfg_stamp: u64) -> u64 {
    let mut h = DefaultHasher::new();
    cfg_stamp.hash(&mut h);
    file_sig(&dir.join("trip.json"), &mut h);
    file_sig(&dir.join("track.json"), &mut h);
    if let Ok(rd) = std::fs::read_dir(dir.join("entries")) {
        let mut v: Vec<_> = rd.flatten().map(|e| e.path()).collect();
        v.sort();
        for p in v {
            file_sig(&p, &mut h);
        }
    }
    h.finish()
}

pub fn file_stamp(p: &Path) -> u64 {
    let mut h = DefaultHasher::new();
    file_sig(p, &mut h);
    h.finish()
}

fn vis_of(item: Option<&str>, parent_public: bool) -> bool {
    // public only if the parent is public AND the item says nothing or "public"; any other value (a typo,
    // "Guest", "friends") counts as guest, so a mistake never makes something public
    parent_public && matches!(item, None | Some("public"))
}

fn str_of<'a>(v: &'a Value, k: &str) -> Option<&'a str> {
    v.get(k).and_then(|x| x.as_str())
}

fn thin(points: &[Value], maxn: usize) -> Vec<Value> {
    if points.len() <= maxn {
        return points.to_vec();
    }
    let step = points.len() as f64 / maxn as f64;
    let mut out: Vec<Value> = (0..maxn).map(|i| points[(i as f64 * step) as usize].clone()).collect();
    out.push(points[points.len() - 1].clone());
    out
}

fn r4(v: &Value) -> Value {
    json!((v.as_f64().unwrap_or(0.0) * 10000.0).round() / 10000.0)
}

const VIDEO: [&str; 4] = ["mp4", "mov", "m4v", "webm"];
const IMAGE: [&str; 4] = ["jpg", "jpeg", "png", "webp"];

pub fn build_trip(content: &Path, id: &str, cfg: &Value, stamp: u64) -> Result<TripData, String> {
    let tdir = content.join("trips").join(id);
    let t = read_json(&tdir.join("trip.json")).ok_or("trip.json missing or invalid")?;
    let default_vis = str_of(cfg, "visibility").unwrap_or("guest");
    let trip_public = match str_of(&t, "visibility") {
        Some("public") => true,
        None => default_vis == "public",
        _ => false,
    };

    let mut files: Vec<_> = std::fs::read_dir(tdir.join("entries"))
        .map(|rd| rd.flatten().map(|e| e.path()).filter(|p| p.extension().map(|e| e == "json").unwrap_or(false)).collect())
        .unwrap_or_default();
    files.sort();

    let base_cur = t.pointer("/costs/budget/currency").and_then(|c| c.as_str()).unwrap_or("CHF").to_string();
    let mut entries = vec![];
    let mut total = 0.0;
    for ep in files {
        let Some(e) = read_json(&ep) else { continue };
        if str_of(&e, "status").unwrap_or("published") != "published" {
            continue;
        }
        let slug = ep.file_stem().and_then(|s| s.to_str()).unwrap_or("").to_string();
        let day_public = vis_of(str_of(&e, "visibility").filter(|v| *v != "trip"), trip_public);
        let mut media = vec![];
        for m in e.get("media").and_then(|m| m.as_array()).cloned().unwrap_or_default() {
            let Some(src) = str_of(&m, "src") else { continue };
            let Some(rel) = src.strip_prefix("/media/") else { continue };
            let parts: Vec<&str> = rel.split('/').collect();
            if parts.len() != 3 || crate::util::safe_parts(rel).is_none() {
                continue;
            }
            let local = content.join("trips").join(parts[0]).join("media").join(parts[1]).join(parts[2]);
            let Ok(meta) = std::fs::metadata(&local) else { continue };
            let ext = local.extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
            let kind = if VIDEO.contains(&ext.as_str()) {
                "video"
            } else if IMAGE.contains(&ext.as_str()) {
                "image"
            } else {
                continue;
            };
            let mut h = DefaultHasher::new();
            meta.len().hash(&mut h);
            meta.modified().ok().hash(&mut h);
            media.push(json!({
                "src": format!("media/{rel}"),
                "v": format!("{:010x}", h.finish() & 0xff_ffff_ffff),
                "type": kind,
                "caption": m.get("caption"),
                "w": m.get("width"), "h": m.get("height"),
                "vis": if vis_of(str_of(&m, "visibility").filter(|v| *v != "trip"), day_public) { "public" } else { "guest" },
            }));
        }
        let tr = e.get("translations").cloned().unwrap_or(json!({}));
        let en = tr.get("en").cloned().unwrap_or(json!({}));
        let transport = e.get("transport").cloned().filter(|v| !v.is_null()).or_else(|| {
            e.get("transportMode").filter(|v| !v.is_null()).map(|m| {
                json!({"mode": m, "from": e.get("transportFrom"), "to": e.get("transportTo")})
            })
        });
        let costs = e.get("costs").cloned().unwrap_or(json!([]));
        for c in costs.as_array().into_iter().flatten() {
            let cur = c.get("currency").and_then(|x| x.as_str()).unwrap_or(&base_cur);
            if cur == "CHF" {
                total += c.get("amount").and_then(|a| a.as_f64()).unwrap_or(0.0);
            }
        }
        let ll = e.get("coordinates").filter(|c| c.get("lat").is_some()).map(|c| json!([c["lat"], c["lng"]]));
        entries.push(json!({
            "id": slug, "date": e.get("date"), "time": e.get("time"), "tz": e.get("timezone"),
            "title": e.get("title"), "title_en": en.get("title"),
            "text": e.get("content").cloned().unwrap_or(json!("")), "text_en": en.get("content"),
            "place": e.get("location"), "country": e.get("country"), "cc": e.get("countryCode"),
            "ll": ll, "weather": e.get("weather"), "costs": costs, "transport": transport,
            "tags": e.get("tags").cloned().unwrap_or(json!([])),
            "vis": if day_public { "public" } else { "guest" },
            "media": media,
        }));
    }

    let track = read_json(&tdir.join("track.json")).map(|tj| {
        let segs: Vec<Value> = tj.get("segments").and_then(|s| s.as_array()).cloned().unwrap_or_default().iter().map(|s| {
            let pts: Vec<Value> = s.get("points").and_then(|p| p.as_array()).cloned().unwrap_or_default();
            let pts: Vec<Value> = thin(&pts, 120).iter().map(|p| json!([r4(&p[0]), r4(&p[1])])).collect();
            json!({"day": s.get("day"), "mode": s.get("mode"), "pts": pts})
        }).collect();
        Value::Array(segs)
    });

    let cover = str_of(&t, "cover").and_then(|c| c.strip_prefix("/media/")).map(|c| format!("media/{c}")).or_else(|| {
        entries.iter().flat_map(|e| e["media"].as_array().cloned().unwrap_or_default()).find(|m| m["type"] == "image").and_then(|m| m["src"].as_str().map(String::from))
    });
    let people: Vec<Value> = t.get("people").and_then(|p| p.as_array()).cloned().unwrap_or_default().iter().map(|p| {
        json!(str_of(p, "nickname").map(String::from).unwrap_or_else(|| str_of(p, "name").unwrap_or("").split(' ').next().unwrap_or("").to_string()))
    }).collect();
    let countries: std::collections::BTreeSet<String> = entries.iter().filter_map(|e| e["cc"].as_str().map(String::from)).collect();

    let mut trip = Map::new();
    trip.insert("id".into(), json!(id));
    for (k, src) in [("title", "title"), ("tagline", "tagline"), ("intro", "intro"), ("accent", "accent")] {
        trip.insert(k.into(), t.get(src).cloned().unwrap_or(Value::Null));
    }
    trip.insert("from".into(), t.pointer("/dates/from").cloned().unwrap_or(Value::Null));
    trip.insert("to".into(), t.pointer("/dates/to").cloned().unwrap_or(Value::Null));
    trip.insert("vis".into(), json!(if trip_public { "public" } else { "guest" }));
    trip.insert("cover".into(), json!(cover));
    trip.insert("people".into(), Value::Array(people));
    trip.insert("budget".into(), t.pointer("/costs/budget").cloned().unwrap_or(Value::Null));
    trip.insert("costTotalCHF".into(), json!((total * 100.0f64).round() / 100.0));
    trip.insert("countries".into(), json!(countries));
    trip.insert("entries".into(), Value::Array(entries));
    trip.insert("track".into(), track.unwrap_or(Value::Null));
    let full = Value::Object(trip);

    let public = trip_public.then(|| public_view(&full));
    let public_media = public.as_ref().map(media_set).unwrap_or_default();
    let day_ids = full["entries"].as_array().into_iter().flatten().filter_map(|e| e["id"].as_str().map(String::from)).collect();
    Ok(TripData {
        stamp,
        guest_json: serde_json::to_string(&full).map_err(|e| e.to_string())?,
        public_json: public.as_ref().map(|p| serde_json::to_string(p).unwrap_or_default()),
        index_guest: index_row(&full, false),
        index_public: public.as_ref().map(|p| index_row(p, true)),
        public_media,
        day_ids,
    })
}

/// What a visitor without a session gets: no costs, no budget, no guest-only days or photos, and nothing
/// derived from them (track pieces of guest days, their countries, a guest photo as cover).
fn public_view(t: &Value) -> Value {
    let mut t = t.clone();
    let o = t.as_object_mut().unwrap();
    o.remove("budget");
    o.remove("costTotalCHF");
    if let Some(Value::Array(es)) = o.get_mut("entries") {
        es.retain(|e| e["vis"] == "public");
        for e in es.iter_mut() {
            let eo = e.as_object_mut().unwrap();
            eo.remove("costs");
            if let Some(Value::Array(ms)) = eo.get_mut("media") {
                ms.retain(|m| m["vis"] == "public");
            }
        }
    }
    let es = o["entries"].as_array().cloned().unwrap_or_default();
    let days: HashSet<String> = es.iter().filter_map(|e| e["date"].as_str().map(String::from)).collect();
    if let Some(Value::Array(segs)) = o.get_mut("track") {
        segs.retain(|s| s["day"].as_str().map(|d| days.contains(d)).unwrap_or(false));
    }
    let countries: std::collections::BTreeSet<String> = es.iter().filter_map(|e| e["cc"].as_str().map(String::from)).collect();
    o.insert("countries".into(), json!(countries));
    let images: Vec<String> = es.iter().flat_map(|e| e["media"].as_array().cloned().unwrap_or_default()).filter(|m| m["type"] == "image").filter_map(|m| m["src"].as_str().map(String::from)).collect();
    let cover_ok = o["cover"].as_str().map(|c| images.iter().any(|i| i == c)).unwrap_or(false);
    if !cover_ok {
        o.insert("cover".into(), json!(images.first()));
    }
    t
}

fn media_set(t: &Value) -> HashSet<String> {
    t["entries"].as_array().into_iter().flatten().flat_map(|e| e["media"].as_array().cloned().unwrap_or_default())
        .filter_map(|m| m["src"].as_str().and_then(|s| s.strip_prefix("media/")).map(String::from)).collect()
}

fn index_row(t: &Value, public: bool) -> Value {
    let es = t["entries"].as_array().cloned().unwrap_or_default();
    let lls: Vec<(f64, f64)> = es.iter().filter_map(|e| Some((e["ll"][0].as_f64()?, e["ll"][1].as_f64()?))).collect();
    let n = lls.len() as f64;
    let mut row = Map::new();
    for k in ["id", "title", "tagline", "from", "to", "cover", "countries", "people", "vis"] {
        row.insert(k.into(), t[k].clone());
    }
    if !public {
        row.insert("costTotalCHF".into(), t["costTotalCHF"].clone());
        row.insert("budget".into(), t["budget"].clone());
    }
    row.insert("days".into(), json!(es.len()));
    row.insert("photos".into(), json!(es.iter().map(|e| e["media"].as_array().map(|m| m.len()).unwrap_or(0)).sum::<usize>()));
    row.insert("center".into(), if lls.is_empty() { Value::Null } else { json!([lls.iter().map(|l| l.0).sum::<f64>() / n, lls.iter().map(|l| l.1).sum::<f64>() / n]) });
    row.insert("hasTrack".into(), json!(!t["track"].is_null()));
    Value::Object(row)
}

pub fn build_index(cfg: &Value, rows: Vec<&Value>) -> String {
    let mut rows: Vec<Value> = rows.into_iter().cloned().collect();
    rows.sort_by(|a, b| b["from"].as_str().unwrap_or("").cmp(a["from"].as_str().unwrap_or("")));
    serde_json::to_string(&json!({
        "title": cfg.get("title"), "tagline": cfg.get("tagline"),
        "locales": cfg.get("languages").or_else(|| cfg.get("locales")),
        "currency": cfg.get("currency").or_else(|| cfg.get("baseCurrency")), "trips": rows
    })).unwrap_or_default()
}
