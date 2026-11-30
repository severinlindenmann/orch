//! GET media/<trip>/<day>/<file>[?w=640|1280|2000][&v=hash][&g=guest-token]
//! Resized JPEG generated once, cached on disk under $DATA_DIR/cache, served with ETag + immutable.
//! Videos and originals go through ServeFile (HTTP Range, Last-Modified).
use crate::{err, util, Res, Q, S};
use axum::body::Body;
use axum::extract::{Path, Query, State};
use axum::http::{header, HeaderMap, Request, StatusCode};
use axum::response::IntoResponse;
use image::{DynamicImage, ImageDecoder};
use tower::ServiceExt;
use tower_http::services::ServeFile;

pub const WIDTHS: [u32; 3] = [640, 1280, 2000];

pub fn resize_jpeg(src: &[u8], w: u32) -> Result<Vec<u8>, String> {
    use fast_image_resize::{images::Image, FilterType, PixelType, ResizeAlg, ResizeOptions, Resizer};
    let reader = image::ImageReader::new(std::io::Cursor::new(src)).with_guessed_format().map_err(|e| e.to_string())?;
    let mut dec = reader.into_decoder().map_err(|e| e.to_string())?;
    let orient = dec.orientation().unwrap_or(image::metadata::Orientation::NoTransforms);
    let mut img = DynamicImage::from_decoder(dec).map_err(|e| e.to_string())?;
    img.apply_orientation(orient);
    let rgb = DynamicImage::ImageRgb8(img.to_rgb8());
    drop(img);
    let (sw, sh) = (rgb.width(), rgb.height());
    let tw = w.min(sw);
    let th = (((sh as f64) * (tw as f64) / (sw as f64)).round() as u32).max(1);
    let mut dst = Image::new(tw, th, PixelType::U8x3);
    if tw == sw {
        dst.buffer_mut().copy_from_slice(rgb.as_bytes());
    } else {
        Resizer::new()
            .resize(&rgb, &mut dst, &ResizeOptions::new().resize_alg(ResizeAlg::Convolution(FilterType::CatmullRom)))
            .map_err(|e| e.to_string())?;
    }
    let mut out = Vec::with_capacity(200_000);
    image::codecs::jpeg::JpegEncoder::new_with_quality(&mut out, 80)
        .encode(dst.buffer(), tw, th, image::ExtendedColorType::Rgb8)
        .map_err(|e| e.to_string())?;
    Ok(out)
}

const IMMUTABLE: &str = "max-age=31536000, immutable";

pub async fn media(State(app): S, Path((trip, day, file)): Path<(String, String, String)>, headers: HeaderMap, Query(q): Q) -> Res {
    let guest = crate::auth::reader(&app, &headers, &q).is_some();
    let rel = format!("{trip}/{day}/{file}");
    if util::safe_parts(&rel).is_none() {
        return Err(err(404, "not found"));
    }
    let a = app.clone();
    let t2 = trip.clone();
    let td = tokio::task::spawn_blocking(move || a.trip(&t2)).await.map_err(|_| err(500, "join"))?;
    let td = td.ok_or_else(|| err(404, "not found"))?;
    let public_ok = td.public_media.contains(&rel);
    if !guest && !public_ok {
        return Err(err(404, "not found")); // same answer as a missing file
    }
    let vis = if public_ok { "public" } else { "private" };
    let path = app.content.join("trips").join(&trip).join("media").join(&day).join(&file);
    let meta = tokio::fs::metadata(&path).await.map_err(|_| err(404, "not found"))?;
    let ext = path.extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
    let has_v = q.contains_key("v");
    let cc = if has_v { format!("{vis}, {IMMUTABLE}") } else { format!("{vis}, max-age=300, must-revalidate") };

    let w: Option<u32> = match q.get("w") {
        None => None,
        Some(s) => Some(*s.parse::<u32>().ok().filter(|w| WIDTHS.contains(w)).as_ref().ok_or_else(|| err(400, "w must be 640, 1280 or 2000"))?),
    };
    let is_img = matches!(ext.as_str(), "jpg" | "jpeg" | "png");
    let (Some(w), true) = (w, is_img) else {
        // video, webp or original: ServeFile gives Range + Last-Modified
        let mut req = Request::new(Body::empty());
        *req.headers_mut() = headers.clone();
        let mut resp = ServeFile::new(&path).oneshot(req).await.map_err(|_| err(500, "serve"))?.into_response();
        resp.headers_mut().insert(header::CACHE_CONTROL, cc.parse().unwrap());
        return Ok(resp);
    };

    let mtime = meta.modified().ok().and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok()).map(|d| d.as_nanos()).unwrap_or(0);
    let key = util::sha_hex(format!("{rel}|{}|{mtime}|{w}", meta.len()).as_bytes())[..32].to_string();
    let etag = format!("\"{key}\"");
    let mut h = HeaderMap::new();
    h.insert(header::ETAG, etag.parse().unwrap());
    h.insert(header::CACHE_CONTROL, cc.parse().unwrap());
    h.insert(header::CONTENT_TYPE, "image/jpeg".parse().unwrap());
    if headers.get(header::IF_NONE_MATCH).and_then(|v| v.to_str().ok()) == Some(etag.as_str()) {
        return Ok((StatusCode::NOT_MODIFIED, h).into_response());
    }
    let cpath = app.cache.join(&key[..2]).join(format!("{key}.jpg"));
    if let Ok(bytes) = tokio::fs::read(&cpath).await {
        return Ok((h, bytes).into_response());
    }
    // one resize per key, however many requests arrive together
    let lock = app.inflight.lock().unwrap().entry(key.clone()).or_default().clone();
    let _g = lock.lock().await;
    let result = async {
        if let Ok(bytes) = tokio::fs::read(&cpath).await {
            return Ok(bytes);
        }
        let _permit = app.resize_sem.acquire().await.map_err(|_| err(500, "sem"))?;
        let src = tokio::fs::read(&path).await.map_err(|_| err(404, "not found"))?;
        let out = tokio::task::spawn_blocking(move || resize_jpeg(&src, w)).await.map_err(|_| err(500, "join"))?.map_err(|e| err(415, &format!("cannot decode image: {e}")))?;
        if let Err(e) = util::atomic_write(&cpath, &out) {
            eprintln!("cache write {}: {e}", cpath.display());
        }
        Ok::<Vec<u8>, crate::E>(out)
    }.await;
    app.inflight.lock().unwrap().remove(&key);
    Ok((h, result?).into_response())
}
