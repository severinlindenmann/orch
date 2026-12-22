//! Chat previews of file links (contracts/publish-api.md "Chat preview cards"): tags, cards, the sender's preview.
mod common;
use base64::Engine;
use common::*;
use orch_publish::{card, preview::check_jpeg};
use serde_json::{json, Value};

type Ws = (String, String);

/// A JPEG of the card's size as far as the server looks: marker by marker, never decoded.
fn jpeg_of(w: u16, h: u16, extra: &[u8]) -> Vec<u8> {
    let mut b = vec![0xFF, 0xD8];
    b.extend([0xFF, 0xE0, 0, 16]);
    b.extend(b"JFIF\0\x01\x01\0\0\x01\0\x01\0\0");
    b.extend(extra);
    b.extend([0xFF, 0xDB, 0, 4, 0, 1]);
    b.extend([0xFF, 0xC0, 0, 11, 8]);
    b.extend(h.to_be_bytes());
    b.extend(w.to_be_bytes());
    b.extend([1, 1, 0x11, 0]);
    b.extend([0xFF, 0xC4, 0, 4, 0, 1]);
    b.extend([0xFF, 0xDA, 0, 8, 1, 1, 0, 0, 63, 0]);
    b.extend([1, 2, 0xFF, 0x00, 3, 0xFF, 0xD0, 4]);
    b.extend([0xFF, 0xD9]);
    b
}
fn jpeg() -> Vec<u8> {
    jpeg_of(1200, 630, &[])
}
fn b64(b: &[u8]) -> String {
    base64::engine::general_purpose::STANDARD.encode(b)
}

async fn share(t: &T, ws: &Ws) -> String {
    let r = t.api(ws, "POST", "/v1/files?days=7", vector_blob()).await;
    assert_eq!(r.status, 201, "{}", r.text());
    r.json()["id"].as_str().unwrap().to_string()
}
async fn frame(t: &T, ws: &Ws, q: &str) -> Value {
    let uri = format!("/v1/preview-frame{q}");
    t.api(ws, "GET", &uri, vec![]).await.json()
}
/// As a sender does: a picture goes with the look its frame had.
async fn put(t: &T, ws: &Ws, id: &str, mut body: Value) -> Resp {
    if body.get("image").is_some() && body.get("look").is_none() {
        body["look"] = frame(t, ws, "").await["look"].clone();
    }
    let uri = format!("/v1/files/{id}/preview");
    t.api(ws, "PUT", &uri, body.to_string().into_bytes()).await
}
async fn get(t: &T, uri: &str) -> Resp {
    call(&t.public, "GET", uri, &[], vec![]).await
}
async fn me(t: &T, ws: &Ws, body: Value) -> Resp {
    t.api(ws, "PATCH", "/v1/me", body.to_string().into_bytes())
        .await
}
/// The value of one tag, still escaped.
fn tag(html: &str, name: &str) -> String {
    let start = html
        .find(&format!("=\"{name}\" content=\""))
        .unwrap_or_else(|| panic!("no {name} in {html}"));
    let rest = &html[start + name.len() + 13..];
    rest[..rest.find('"').unwrap()].to_string()
}
/// Path of an absolute picture address on this server.
fn local(url: &str) -> String {
    url.strip_prefix("https://publish.test").unwrap().into()
}
fn rename(t: &T, ws: &Ws, name: &str) {
    t.st.db
        .lock()
        .unwrap()
        .execute(
            "UPDATE workspaces SET name=?2 WHERE id=?1",
            rusqlite::params![ws.0, name],
        )
        .unwrap();
}

#[tokio::test]
async fn every_link_has_the_private_card() {
    let t = setup();
    let ws = t.workspace("Finance", basic_rights()).await;
    let id = share(&t, &ws).await;
    let p = get(&t, &format!("/f/{id}")).await;
    let html = p.text();
    assert_eq!(tag(&html, "og:title"), "A private file from Finance");
    assert_eq!(
        tag(&html, "og:description"),
        "Encrypted. Only people with the full link can open it."
    );
    assert_eq!(tag(&html, "twitter:card"), "summary_large_image");
    assert_eq!(
        (
            tag(&html, "og:image:width"),
            tag(&html, "og:image:height"),
            tag(&html, "og:image:type")
        ),
        ("1200".into(), "630".into(), "image/png".into())
    );
    // an app would open og:url instead of the pasted link, and that address has no key
    assert!(!html.contains("og:url"));
    assert!(!html.contains("__"), "a marker is left in the page");
    let image = tag(&html, "og:image");
    assert!(image.starts_with(&format!("https://publish.test/f/{id}/card.png?v=")));
    let c = get(&t, &local(&image)).await;
    assert_eq!(c.status, 200);
    assert_eq!(c.headers["content-type"], "image/png");
    assert_eq!(c.headers["x-content-type-options"], "nosniff");
    assert_eq!(&c.body[..8], b"\x89PNG\r\n\x1a\n");
    assert_eq!(&c.body[16..24], [0, 0, 4, 176, 0, 0, 2, 118]); // 1200 x 630
    assert!(c.body.len() < 300 * 1024, "{} bytes", c.body.len());

    // another look is another address
    assert_eq!(me(&t, &ws, json!({"color": "pink"})).await.status, 200);
    let again = tag(&get(&t, &format!("/f/{id}")).await.text(), "og:image");
    assert_ne!(image, again);

    // "show on shared pages" off: the card names nobody
    me(&t, &ws, json!({"show_on_shared_pages": false})).await;
    let html = get(&t, &format!("/f/{id}")).await.text();
    assert_eq!(tag(&html, "og:title"), "A private file");
    assert!(!html.contains("Finance"));
}

#[tokio::test]
async fn an_ended_link_shows_the_ended_card_and_names_nobody() {
    let t = setup();
    let ws = t.workspace("Finance", basic_rights()).await;
    let id = share(&t, &ws).await;
    put(
        &t,
        &ws,
        &id,
        json!({"kind": "photo", "image": b64(&jpeg())}),
    )
    .await;
    t.st.db
        .lock()
        .unwrap()
        .execute("UPDATE files SET expires_at='2000-01-01T00:00:00Z'", [])
        .unwrap();
    for (path, status) in [(format!("/f/{id}"), 410), ("/f/f_nope".to_string(), 404)] {
        let p = get(&t, &path).await;
        assert_eq!(p.status, status);
        let html = p.text();
        assert_eq!(tag(&html, "og:title"), "This link has ended");
        assert_eq!(
            tag(&html, "og:image"),
            "https://publish.test/_/link-ended.png"
        );
        assert!(!html.contains("Finance"));
    }
    assert_eq!(get(&t, &format!("/f/{id}/card.png")).await.status, 410);
    assert_eq!(get(&t, &format!("/f/{id}/preview.jpg")).await.status, 410);
    let c = get(&t, "/_/link-ended.png").await;
    assert_eq!((c.status.as_u16(), &c.body[1..4]), (200, &b"PNG"[..]));
}

#[tokio::test]
async fn a_photo_preview_is_shown_replaced_and_removed() {
    let t = setup();
    let ws = t.workspace("Hiking club", basic_rights()).await;
    let id = share(&t, &ws).await;
    let r = put(
        &t,
        &ws,
        &id,
        json!({"kind": "photo", "text": "Sunday & the lake", "image": b64(&jpeg())}),
    )
    .await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["title"], "A photo from Hiking club");
    let html = get(&t, &format!("/f/{id}")).await.text();
    assert_eq!(tag(&html, "og:title"), "A photo from Hiking club");
    assert_eq!(tag(&html, "og:description"), "Sunday &amp; the lake");
    assert_eq!(tag(&html, "og:image:type"), "image/jpeg");
    let pic = get(&t, &local(&tag(&html, "og:image"))).await;
    assert_eq!(pic.body, jpeg());
    assert_eq!(pic.headers["content-type"], "image/jpeg");
    assert_eq!(pic.headers["x-content-type-options"], "nosniff");
    let l = t.api(&ws, "GET", "/v1/files", vec![]).await.json();
    assert_eq!(l["items"][0]["preview"], "photo");

    // new content behind the link: the old picture is gone at once
    let uri = format!("/v1/files/{id}");
    assert_eq!(t.api(&ws, "PUT", &uri, vector_blob()).await.status, 200);
    let html = get(&t, &format!("/f/{id}")).await.text();
    assert_eq!(tag(&html, "og:title"), "A private file from Hiking club");
    assert_eq!(get(&t, &format!("/f/{id}/preview.jpg")).await.status, 404);

    // a kind without a picture, then removed by the sender
    let r = put(&t, &ws, &id, json!({"kind": "spreadsheet"})).await;
    assert_eq!(r.json()["title"], "A spreadsheet from Hiking club");
    let c = get(&t, &local(r.json()["image"].as_str().unwrap())).await;
    assert_eq!((c.status.as_u16(), &c.body[1..4]), (200, &b"PNG"[..]));
    let del = format!("/v1/files/{id}/preview");
    for _ in 0..2 {
        assert_eq!(t.api(&ws, "DELETE", &del, vec![]).await.status, 204);
    }
    let l = t.api(&ws, "GET", "/v1/files", vec![]).await.json();
    assert_eq!(l["items"][0]["preview"], Value::Null);
}

#[tokio::test]
async fn the_admin_removes_a_preview_and_a_deleted_file_leaves_none() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let id = share(&t, &ws).await;
    let body = json!({"kind": "photo", "image": b64(&jpeg())});
    put(&t, &ws, &id, body.clone()).await;
    let l = t.adm("GET", "/admin/api/files", Value::Null).await.json();
    assert_eq!(l["items"][0]["preview"], "photo");
    let uri = format!("/admin/api/files/{id}/preview");
    assert_eq!(
        call(&t.admin, "DELETE", &uri, &[], vec![]).await.status,
        401
    );
    assert_eq!(t.adm("DELETE", &uri, Value::Null).await.status, 204);
    assert_eq!(get(&t, &format!("/f/{id}/preview.jpg")).await.status, 404);
    assert_eq!(get(&t, &format!("/f/{id}/blob")).await.status, 200);

    put(&t, &ws, &id, body).await;
    let uri = format!("/v1/files/{id}");
    assert_eq!(t.api(&ws, "DELETE", &uri, vec![]).await.status, 204);
    let left: i64 =
        t.st.db
            .lock()
            .unwrap()
            .query_row("SELECT count(*) FROM previews", [], |r| r.get(0))
            .unwrap();
    assert_eq!(left, 0);
}

#[tokio::test]
async fn the_workspace_switch_removes_every_preview() {
    let t = setup();
    let ws = t.workspace("Finance", basic_rights()).await;
    let id = share(&t, &ws).await;
    let body = json!({"kind": "photo", "image": b64(&jpeg())});
    put(&t, &ws, &id, body.clone()).await;
    let r = me(&t, &ws, json!({"link_previews": false})).await;
    assert_eq!(
        (r.status.as_u16(), &r.json()["link_previews"]),
        (200, &json!(false))
    );
    let html = get(&t, &format!("/f/{id}")).await.text();
    assert_eq!(tag(&html, "og:title"), "A private file from Finance");
    assert_eq!(get(&t, &format!("/f/{id}/preview.jpg")).await.status, 404);
    assert_eq!(put(&t, &ws, &id, body).await.status, 409);
    assert_eq!(
        me(&t, &ws, json!({"link_previews": "no"})).await.status,
        422
    );
    // on again brings nothing back: they were removed
    me(&t, &ws, json!({"link_previews": true})).await;
    assert_eq!(get(&t, &format!("/f/{id}/preview.jpg")).await.status, 404);
}

#[tokio::test]
async fn only_the_own_workspace_with_the_files_right_sets_a_preview() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let other = t.workspace("B", basic_rights()).await;
    let id = share(&t, &ws).await;
    let body = json!({"kind": "pdf"});
    assert_eq!(put(&t, &other, &id, body.clone()).await.status, 404);
    let bad = (ws.0.clone(), "orp_wrong".to_string());
    assert_eq!(put(&t, &bad, &id, body.clone()).await.status, 401);
    let uri = format!("/v1/files/{id}/preview");
    assert_eq!(t.api(&other, "DELETE", &uri, vec![]).await.status, 404);
    assert_eq!(get(&t, "/v1/preview-frame").await.status, 401);
    let f = frame(&t, &ws, "?mosaic=1").await;
    assert!(f["png"].as_str().unwrap().starts_with("iVBOR")); // a PNG
    let no = t
        .workspace("C", json!({"files": false, "apps": true}))
        .await;
    assert_eq!(put(&t, &no, &id, body).await.status, 403);
}

/// The file page decrypts in the browser with the key in its address: no text may become markup in it.
#[tokio::test]
async fn hostile_names_and_texts_stay_inert() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let id = share(&t, &ws).await;
    let clean = get(&t, &format!("/f/{id}")).await;
    let shape = |html: &str| {
        (
            html.matches('<').count(),
            html.matches('>').count(),
            html.matches('"').count(),
        )
    };
    let csp = clean.headers["content-security-policy"].clone();
    for evil in [
        "\"><script>alert(1)</script>",
        "</head><body onload=alert(1)>",
        "'\"><img src=x onerror=alert(1)>",
        "\" http-equiv=\"refresh\" content=\"0;url=https://evil.example\"",
        "--><svg/onload=alert(1)>",
        "</title><base href=//evil.example>",
        "__CHAT_TAGS__ __FRAME_URL__ $0 $1 {} %s",
        "&quot;&gt;&lt;script&gt;",
        "&#34;&#62;<x>",
        "a\u{202e}b\u{0}c\u{2028}<d>\r\n\"e",
    ] {
        rename(&t, &ws, evil);
        for kind in [None, Some("pdf")] {
            if let Some(k) = kind {
                assert_eq!(put(&t, &ws, &id, json!({"kind": k})).await.status, 200);
            } else {
                t.api(&ws, "DELETE", &format!("/v1/files/{id}/preview"), vec![])
                    .await;
            }
            let p = get(&t, &format!("/f/{id}")).await;
            let html = p.text();
            // the same tags and attributes as with a harmless name, only the words differ
            assert_eq!(shape(&html), shape(&clean.text()), "{evil}");
            for bad in ["<script>", "<img", "<svg/", "<base", "http-equiv=\"refresh"] {
                assert!(!html.contains(bad), "{evil}: {bad}");
            }
            assert!(
                !html.contains(['\u{202e}', '\u{0}', '\u{2028}', '\r']),
                "{evil}"
            );
            assert_eq!(p.headers["content-security-policy"], csp);
            let c = get(&t, &local(&tag(&html, "og:image"))).await;
            assert_eq!(c.status, 200, "the card of {evil} is drawn");
        }
        // the sender's text: escaped, or refused when it is not one plain line
        let r = put(&t, &ws, &id, json!({"kind": "pdf", "text": evil})).await;
        if r.status == 200 {
            let html = get(&t, &format!("/f/{id}")).await.text();
            assert_eq!(shape(&html), shape(&clean.text()), "text {evil}");
        } else {
            assert_eq!(r.status, 422);
        }
    }
    // an address that is no file id is not repeated in the page
    let p = get(&t, "/f/f_%22%3E%3Cscript%3Ealert(1)%3C%2Fscript%3E").await;
    assert_eq!(p.status, 404);
    assert!(!p.text().contains("alert(1)"));
}

#[tokio::test]
async fn bad_previews_are_refused() {
    let t = setup();
    let ws = t.workspace("A", basic_rights()).await;
    let id = share(&t, &ws).await;
    let big = vec![0u8; 300 * 1024 + 1];
    for (body, status) in [
        (json!({}), 422),
        (json!({"kind": "exe"}), 422),
        (json!({"kind": "photo", "title": "My own title"}), 422),
        (json!({"kind": "photo", "text": "x".repeat(161)}), 422),
        (json!({"kind": "photo", "text": "two\nlines"}), 422),
        (json!({"kind": "photo", "image": "%%%"}), 422),
        (
            json!({"kind": "photo", "image": b64(b"<svg onload=alert(1)>")}),
            422,
        ),
        (json!({"kind": "video", "image": b64(&jpeg())}), 422),
        (json!({"kind": "photo", "image": b64(&big)}), 413),
    ] {
        let r = put(&t, &ws, &id, body.clone()).await;
        assert_eq!(r.status, status, "{:.80}", body.to_string());
    }
    let html = get(&t, &format!("/f/{id}")).await.text();
    assert_eq!(tag(&html, "og:title"), "A private file from A");
}

#[test]
fn a_jpeg_carries_nothing_but_the_picture() {
    assert_eq!(check_jpeg(&jpeg()), Ok(()));
    let bad = |b: Vec<u8>| assert!(check_jpeg(&b).is_err());
    bad(jpeg_of(1201, 630, &[]));
    bad(jpeg_of(630, 1200, &[]));
    bad(jpeg_of(1200, 630, b"\xFF\xE1\0\x08Exif\0\0")); // EXIF (place, time)
    bad(jpeg_of(1200, 630, b"\xFF\xFE\0\x06note")); // comment
    bad(jpeg_of(1200, 630, b"\xFF\xE2\0\x04ab")); // colour profile
    let mut after = jpeg();
    after.extend(b"PK\x03\x04");
    bad(after);
    // cut at every place: refused, never a panic
    let j = jpeg();
    for n in 0..j.len() {
        assert!(check_jpeg(&j[..n]).is_err(), "cut at {n}");
    }
}

/// contracts/vectors/look-v1.json `default`: the card uses the same colour and letter as every other badge.
#[test]
fn the_automatic_look_is_the_contract_one() {
    let v: Value =
        serde_json::from_str(include_str!("../../contracts/vectors/look-v1.json")).unwrap();
    for c in v["default"].as_array().unwrap() {
        let name = c["name"].as_str().unwrap();
        assert_eq!(
            card::default_color(name),
            c["color"].as_str().unwrap(),
            "{name}"
        );
        assert_eq!(
            card::letter(name).to_string(),
            c["letter"].as_str().unwrap(),
            "{name}"
        );
    }
}

/// Writes every card to `$CARD_OUT` for a look at them (nothing without it).
#[tokio::test]
async fn write_cards() {
    let Ok(out) = std::env::var("CARD_OUT") else {
        return;
    };
    let t = setup();
    let ws = t.workspace("Finance", basic_rights()).await;
    let id = share(&t, &ws).await;
    let save = |n: &str, b: &[u8]| std::fs::write(format!("{out}/{n}.png"), b).unwrap();
    save("ended", &get(&t, "/_/link-ended.png").await.body);
    let looks = [
        ("Finance", json!({"icon": "wallet", "color": "amber"})),
        ("Hiking club", json!({"icon": null, "color": "teal"})),
        (
            "The long name of a department in a big company",
            json!({"icon": "code", "color": "indigo"}),
        ),
        ("東京 🚀", json!({"icon": "house", "color": "red"})),
    ];
    for (i, (name, look)) in looks.iter().enumerate() {
        rename(&t, &ws, name);
        assert_eq!(me(&t, &ws, look.clone()).await.status, 200);
        t.api(&ws, "DELETE", &format!("/v1/files/{id}/preview"), vec![])
            .await;
        let c = get(&t, &format!("/f/{id}/card.png")).await;
        save(&format!("private-{i}"), &c.body);
        let f = frame(&t, &ws, "").await;
        let png = base64::engine::general_purpose::STANDARD
            .decode(f["png"].as_str().unwrap())
            .unwrap();
        save(&format!("frame-{i}"), &png);
    }
    for k in card::KINDS {
        put(&t, &ws, &id, json!({"kind": k.id})).await;
        let c = get(&t, &format!("/f/{id}/card.png")).await;
        save(&format!("type-{}", k.id), &c.body);
    }
    me(&t, &ws, json!({"show_on_shared_pages": false})).await;
    t.api(&ws, "DELETE", &format!("/v1/files/{id}/preview"), vec![])
        .await;
    save(
        "private-off",
        &get(&t, &format!("/f/{id}/card.png")).await.body,
    );
}

#[tokio::test]
async fn preview_pictures_count_towards_the_storage_limit() {
    let t = setup_with(|c| c.workspace_max_mb = 1);
    let ws = t.workspace("Finance", basic_rights()).await;
    let mut table = vec![0xFF, 0xDB, 0xFF, 0xFF];
    table.resize(65537, 0);
    let body = json!({"kind": "photo", "image": b64(&jpeg_of(1200, 630, &table.repeat(4)))});
    let mut got = vec![];
    for _ in 0..5 {
        let id = share(&t, &ws).await;
        got.push(put(&t, &ws, &id, body.clone()).await.status.as_u16());
        // the same picture again takes the place of the old one
        if got.last() == Some(&200) {
            assert_eq!(put(&t, &ws, &id, body.clone()).await.status, 200);
        }
        if got.last() == Some(&507) {
            break;
        }
    }
    assert_eq!(got, [200, 200, 200, 507]);
}

#[tokio::test]
async fn hiding_the_name_also_drops_the_pictures_that_carry_it() {
    let t = setup();
    let ws = t.workspace("Finance", basic_rights()).await;
    let id = share(&t, &ws).await;
    put(
        &t,
        &ws,
        &id,
        json!({"kind": "photo", "image": b64(&jpeg())}),
    )
    .await;
    let old = frame(&t, &ws, "").await["look"].clone();
    me(&t, &ws, json!({"show_on_shared_pages": false})).await;
    // a picture that was on its way with the name in it is refused, one without a look too
    for look in [old, Value::Null] {
        let late = json!({"kind": "photo", "image": b64(&jpeg()), "look": look});
        assert_eq!(put(&t, &ws, &id, late).await.status, 409);
    }
    assert_eq!(get(&t, &format!("/f/{id}/preview.jpg")).await.status, 404);
    let html = get(&t, &format!("/f/{id}")).await.text();
    assert_eq!(tag(&html, "og:title"), "A photo");
    assert!(tag(&html, "og:image").contains("/card.png") && !html.contains("Finance"));
}
