//! Chat previews of file links: the `<meta>` tags of the file page, the card pictures, and the preview the sender's
//! computer may put next to the encrypted file (contracts/publish-api.md "Chat preview cards"). A preview is NOT
//! encrypted: anyone with the address of the file page, key or no key, can read it.
use crate::card::{self, Who};
use crate::db::{self, Preview, Workspace};
use crate::err::{ApiError, ApiResult};
use crate::{files, util, State};
use axum::body::Bytes;
use axum::extract::{Path, Query, State as St};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use base64::Engine;
use serde::Deserialize;
use serde_json::{json, Value};

pub const MAX_IMAGE: usize = 300 * 1024;
pub const MAX_TEXT: usize = 160;
/// The JSON body: the picture as base64 plus the few words around it.
const MAX_BODY: usize = MAX_IMAGE / 3 * 4 + 4096;

/// What a chat app is told about one address.
struct Told {
    title: String,
    text: String,
    image: String,
    image_type: &'static str,
}

fn from(who: Option<&Who>, what: &str) -> String {
    match who {
        Some(w) => format!("{what} from {}", w.name),
        None => what.to_string(),
    }
}

fn card_svg(who: Option<&Who>, p: Option<&Preview>) -> String {
    match p.and_then(|p| card::kind(&p.kind)) {
        Some(k) => card::typed(who, k),
        None => card::private(who),
    }
}

/// The workspace of a live file and the preview it shows now (none while the workspace has previews off).
fn shown(st: &State, id: &str) -> ApiResult<(Workspace, Option<Preview>)> {
    let row = files::state_of(st, id)?;
    let c = st.db.lock().unwrap();
    let w = db::get_workspace(&c, &row.workspace)?
        .ok_or_else(|| ApiError::not_found("No such file."))?;
    let p = if w.link_previews {
        db::get_preview(&c, id)?
    } else {
        None
    };
    Ok((w, p))
}

fn told(st: &State, id: &str) -> Told {
    let base = &st.cfg.public_url;
    let Ok((w, p)) = shown(st, id) else {
        return Told {
            title: "This link has ended".into(),
            text: "Ask the sender for a new link.".into(),
            image: format!("{base}/_/link-ended.png"),
            image_type: "image/png",
        };
    };
    let who = Who::of(&w);
    let kind = p.as_ref().and_then(|p| card::kind(&p.kind));
    let (title, text) = match (&p, kind) {
        (Some(p), Some(k)) => (
            from(who.as_ref(), k.title),
            p.text
                .clone()
                .unwrap_or_else(|| "The file itself stays private and encrypted.".into()),
        ),
        _ => (
            from(who.as_ref(), "A private file"),
            "Encrypted. Only people with the full link can open it.".into(),
        ),
    };
    let (image, image_type) = match p.as_ref().and_then(|p| p.image.as_ref()) {
        Some(rev) => (format!("{base}/f/{id}/preview.jpg?v={rev}"), "image/jpeg"),
        None => {
            let v = card::version(&card_svg(who.as_ref(), p.as_ref()));
            (format!("{base}/f/{id}/card.png?v={v}"), "image/png")
        }
    };
    Told {
        title,
        text,
        image,
        image_type,
    }
}

/// The `<meta>` block of the file page. The page decrypts the file in the browser, so nothing here may become
/// markup: only these fixed tags, every value escaped for a double-quoted attribute. No `og:url`: a chat app would
/// take it as the link's address, and it has no `#k=` key.
pub fn meta_tags(st: &State, id: &str) -> String {
    // an id nobody could have been given is not repeated in the page
    let known = id.len() <= 40
        && id.starts_with("f_")
        && id[2..].bytes().all(|b| b.is_ascii_alphanumeric());
    let t = told(st, if known { id } else { "" });
    let (w, h) = (card::W.to_string(), card::H.to_string());
    [
        ("property", "og:type", "website"),
        ("property", "og:site_name", "orch"),
        ("property", "og:title", &t.title),
        ("property", "og:description", &t.text),
        ("property", "og:image", &t.image),
        ("property", "og:image:type", t.image_type),
        ("property", "og:image:width", &w),
        ("property", "og:image:height", &h),
        ("property", "og:image:alt", &t.title),
        ("name", "twitter:card", "summary_large_image"),
    ]
    .iter()
    .map(|(attr, name, v)| format!("<meta {attr}=\"{name}\" content=\"{}\">", util::esc(v)))
    .collect()
}

fn picture(kind: &'static str, bytes: Vec<u8>, cache: &'static str) -> Response {
    let mut r = ([(header::CONTENT_TYPE, kind)], bytes).into_response();
    let h = r.headers_mut();
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static(cache));
    h.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    h.insert(
        "content-security-policy",
        HeaderValue::from_static("default-src 'none'; sandbox"),
    );
    h.insert("referrer-policy", HeaderValue::from_static("no-referrer"));
    r
}

// short: a preview that was taken away or a file that ended is gone from shared caches soon
const SHORT: &str = "public, max-age=300";

/// GET /f/<id>/card.png: the card the server draws (private, or the kind of file).
pub async fn card_png(St(st): St<State>, Path(id): Path<String>) -> ApiResult<Response> {
    let (w, p) = shown(&st, &id)?;
    let svg = card_svg(Who::of(&w).as_ref(), p.as_ref());
    let png = card::png(&st, svg).await?;
    Ok(picture("image/png", png.to_vec(), SHORT))
}

/// GET /f/<id>/preview.jpg: the picture the sender's computer made.
pub async fn preview_jpg(St(st): St<State>, Path(id): Path<String>) -> ApiResult<Response> {
    let (_, p) = shown(&st, &id)?;
    let bytes = match p {
        Some(_) => db::preview_image(&st.db.lock().unwrap(), &id)?,
        None => None,
    };
    let bytes = bytes.ok_or_else(|| ApiError::not_found("No preview."))?;
    Ok(picture("image/jpeg", bytes, SHORT))
}

/// GET /_/link-ended.png: the one card of every link that ended.
pub async fn ended_png(St(st): St<State>) -> ApiResult<Response> {
    let png = card::png(&st, card::ended()).await?;
    Ok(picture("image/png", png.to_vec(), "public, max-age=86400"))
}

#[derive(Deserialize)]
pub struct FrameQ {
    mosaic: Option<String>,
}

/// The look a picture is made with: name, icon and colour, or none while the workspace hides them.
fn look_of(w: &Workspace) -> String {
    card::version(&card::overlay(Who::of(w).as_ref(), false))
}

/// GET /v1/preview-frame: the see-through frame the sender's computer lays over its picture, and its `look`.
pub async fn frame(
    St(st): St<State>,
    h: HeaderMap,
    Query(q): Query<FrameQ>,
) -> ApiResult<Json<Value>> {
    let w = crate::api::auth(&st, &h)?;
    if !w.rights.files {
        return Err(ApiError::forbidden("This workspace may not upload files."));
    }
    let svg = card::overlay(Who::of(&w).as_ref(), q.mosaic.as_deref() == Some("1"));
    let png = card::png(&st, svg).await?;
    let png = base64::engine::general_purpose::STANDARD.encode(png.as_slice());
    Ok(Json(json!({"look": look_of(&w), "png": png})))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Body {
    kind: String,
    text: Option<String>,
    image: Option<String>,
    look: Option<String>,
}

/// PUT /v1/files/<id>/preview {kind, text?, image?, look?}: sets (or swaps) the preview of an own, live file.
pub async fn put(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> ApiResult<Json<Value>> {
    let w = crate::api::auth(&st, &h)?;
    if !w.rights.files {
        return Err(ApiError::forbidden("This workspace may not upload files."));
    }
    files::own_live(&st, &w, &id)?;
    if !w.link_previews {
        return Err(ApiError::conflict(
            "This workspace turned chat previews off.",
        ));
    }
    if body.len() > MAX_BODY {
        return Err(ApiError::too_large(
            "The preview picture is larger than 300 KB.",
        ));
    }
    let b: Body = serde_json::from_slice(&body)
        .map_err(|_| ApiError::invalid("Send {\"kind\": \"photo\", \"text\"?, \"image\"?}."))?;
    let k = card::kind(&b.kind)
        .ok_or_else(|| ApiError::invalid("`kind` is not one of the allowed values."))?;
    let text = match b.text {
        None => None,
        Some(t) => {
            let t = util::valid_line(&t, MAX_TEXT, "text").map_err(ApiError::invalid)?;
            (!t.is_empty()).then_some(t)
        }
    };
    let image = match b.image {
        None => None,
        Some(_) if !matches!(k.id, "photo" | "picture" | "pdf") => {
            return Err(ApiError::invalid(
                "Only a picture or a PDF can carry a picture.",
            ))
        }
        Some(i) => {
            let raw = base64::engine::general_purpose::STANDARD
                .decode(i)
                .map_err(|_| ApiError::invalid("`image` is not base64."))?;
            if raw.len() > MAX_IMAGE {
                return Err(ApiError::too_large(
                    "The preview picture is larger than 300 KB.",
                ));
            }
            check_jpeg(&raw).map_err(ApiError::invalid)?;
            Some(raw)
        }
    };
    {
        let c = st.db.lock().unwrap();
        // under one lock with the write: deleted, or previews switched off meanwhile
        let now = db::get_workspace(&c, &w.id)?;
        // a picture made before the name was hidden or changed must not bring the old one back
        if image.is_some() && now.as_ref().map(look_of) != b.look {
            return Err(ApiError::conflict(
                "The workspace's name or icon changed meanwhile. Make the preview again.",
            ));
        }
        let on = now.is_some_and(|w| w.link_previews);
        if let Some(i) = &image {
            files::quota(&st, &c, &w.id, &id, db::stored(&c, &id)? + i.len() as i64)?;
        }
        if !on || !db::put_preview(&c, &id, k.id, text.as_deref(), image.as_deref())? {
            return Err(ApiError::not_found("No such file."));
        }
    }
    let t = told(&st, &id);
    Ok(Json(
        json!({"id": id, "kind": k.id, "title": t.title, "text": t.text, "image": t.image}),
    ))
}

/// DELETE /v1/files/<id>/preview: back to the private card. Fine when there was none.
pub async fn delete(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> ApiResult<StatusCode> {
    let w = crate::api::auth(&st, &h)?;
    files::own_live(&st, &w, &id)?;
    db::delete_preview(&st.db.lock().unwrap(), &id)?;
    Ok(StatusCode::NO_CONTENT)
}

/// A JPEG of exactly the card's size that carries nothing but the picture: only the segments a picture needs, no
/// EXIF, comment or other data block, and nothing after its end. The server never decodes it.
pub fn check_jpeg(b: &[u8]) -> Result<(), &'static str> {
    const BAD: &str = "`image` must be a plain JPEG picture.";
    const EXTRA: &str = "`image` must be a JPEG without extra data (EXIF, comments, profiles).";
    if b.len() < 4 || b[..2] != [0xFF, 0xD8] {
        return Err(BAD);
    }
    let (mut i, mut sized, mut scanned) = (2usize, false, false);
    loop {
        if *b.get(i).ok_or(BAD)? != 0xFF {
            return Err(BAD);
        }
        let m = *b.get(i + 1).ok_or(BAD)?;
        i += 2;
        if m == 0xD9 {
            return match (sized && scanned, i == b.len()) {
                (true, true) => Ok(()),
                (true, false) => Err(EXTRA),
                _ => Err(BAD),
            };
        }
        let len = u16::from_be_bytes([*b.get(i).ok_or(BAD)?, *b.get(i + 1).ok_or(BAD)?]) as usize;
        let seg = b.get(i + 2..i + len.max(2)).ok_or(BAD)?;
        if len < 2 {
            return Err(BAD);
        }
        i += len;
        match m {
            // JFIF header without a thumbnail
            0xE0 if seg.len() == 14 && seg.starts_with(b"JFIF\0") && seg[12..] == [0, 0] => {}
            0xE0..=0xEF | 0xFE => return Err(EXTRA),
            0xDB | 0xC4 | 0xDD => {}
            0xC0 | 0xC2 => {
                if sized || seg.len() < 6 || seg[0] != 8 {
                    return Err(BAD);
                }
                let (h, w) = (
                    u16::from_be_bytes([seg[1], seg[2]]) as u32,
                    u16::from_be_bytes([seg[3], seg[4]]) as u32,
                );
                if (w, h) != (card::W, card::H) {
                    return Err("`image` must be 1200 x 630 pixels.");
                }
                sized = true;
            }
            0xDA if sized => {
                scanned = true;
                // the coded picture: up to the next marker that is not a stuffed byte or a restart
                loop {
                    let c = *b.get(i).ok_or(BAD)?;
                    if c == 0xFF && !matches!(b.get(i + 1).ok_or(BAD)?, 0x00 | 0xD0..=0xD7) {
                        break;
                    }
                    i += 1;
                }
            }
            _ => return Err(BAD),
        }
    }
}
