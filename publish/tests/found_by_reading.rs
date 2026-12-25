//! ORCH-5022: six faults found by reading the publish server. Each test failed before its fix.
mod common;
use common::*;
use serde_json::json;

const OPEN_STATIC: &str = "name = \"site\"\nstack = \"static\"\nauth = false\n";

async fn open_site(t: &T, files: &[(&str, &str)]) {
    let ws = t.workspace("A", all_rights()).await;
    let mut all = vec![("app.toml", OPEN_STATIC)];
    all.extend_from_slice(files);
    let r = t.api(&ws, "PUT", "/v1/apps/site", bundle(&all)).await;
    assert_eq!(r.status, 200, "{}", r.text());
}

async fn get(t: &T, path: &str) -> Resp {
    call(&t.public, "GET", path, &[], vec![]).await
}

fn ctype(r: &Resp) -> String {
    r.headers["content-type"].to_str().unwrap().to_string()
}

/// "The name must be 1-60 characters" counted bytes: a name of 31 umlauts was refused.
#[tokio::test]
async fn a_workspace_name_is_measured_in_characters() {
    let t = setup();
    let make = |name: String| {
        let t = &t;
        async move {
            t.adm(
                "POST",
                "/admin/api/workspaces",
                json!({"name": name, "rights": basic_rights()}),
            )
            .await
        }
    };
    let r = make("ä".repeat(40)).await;
    assert_eq!(r.status, 201, "{}", r.text());
    let id = r.json()["id"].as_str().unwrap().to_string();
    assert_eq!(make("日".repeat(60)).await.status, 201);
    // the spaces around a name are not part of it
    assert_eq!(make(format!("  {}  ", "x".repeat(60))).await.status, 201);
    // still refused: more than 60 characters, and nothing but spaces
    assert_eq!(make("é".repeat(61)).await.status, 422);
    assert_eq!(make("   ".into()).await.status, 422);

    let uri = format!("/admin/api/workspaces/{id}");
    let r = t.adm("PATCH", &uri, json!({"name": "ö".repeat(31)})).await;
    assert_eq!(r.status, 200, "{}", r.text());
    assert_eq!(r.json()["name"], "ö".repeat(31));
    assert_eq!(
        t.adm("PATCH", &uri, json!({"name": "ö".repeat(61)}))
            .await
            .status,
        422
    );
}

/// A server whose longest life is shorter than the default (MAX_DAYS=3, default 7) refused every upload that
/// named no days: "days must be between 1 and 3", for a number the sender never gave.
#[tokio::test]
async fn the_default_life_never_passes_the_longest_one() {
    let t = setup_with(|c| c.max_days = 3);
    let ws = t.workspace("A", basic_rights()).await;
    let who = t.api(&ws, "GET", "/v1/whoami", vec![]).await.json();
    assert_eq!(
        (who["default_days"].as_i64(), who["max_days"].as_i64()),
        (Some(3), Some(3))
    );

    let r = t.api(&ws, "POST", "/v1/files", vector_blob()).await;
    assert_eq!(r.status, 201, "{}", r.text());
    let ends = r.json()["expires_at"].as_str().unwrap().to_string();
    let in_days = |d: i64| {
        (chrono::Utc::now() + chrono::Duration::days(d))
            .format("%Y-%m-%dT%H:%M:%SZ")
            .to_string()
    };
    assert!(ends > in_days(2) && ends <= in_days(3), "{ends}");

    let app = bundle(&[
        ("app.toml", "name = \"site\"\nstack = \"static\"\n"),
        ("index.html", "<h1>hi</h1>"),
    ]);
    let r = t.api(&ws, "PUT", "/v1/apps/site", app).await;
    assert_eq!(r.status, 200, "{}", r.text());
    // a number the sender does give is still checked
    let r = t.api(&ws, "POST", "/v1/files?days=7", vector_blob()).await;
    assert_eq!(r.status, 422, "{}", r.text());
}

/// `Photo.JPG`, `Page.HTML` and `Notes.MD` were served as a download (application/octet-stream): the table of
/// file endings only knew lower case.
#[tokio::test]
async fn a_static_file_with_an_upper_case_ending_keeps_its_type() {
    let t = setup();
    open_site(
        &t,
        &[
            ("index.html", "<h1>hi</h1>"),
            ("Photo.JPG", "jpg"),
            ("Logo.Png", "png"),
            ("STYLE.CSS", "body{}"),
            ("Page.HTML", "<html><head></head><body>page</body></html>"),
            ("Notes.MD", "# Title\n\ntext\n"),
        ],
    )
    .await;
    assert_eq!(ctype(&get(&t, "/a/site/Photo.JPG").await), "image/jpeg");
    assert_eq!(ctype(&get(&t, "/a/site/Logo.Png").await), "image/png");
    assert_eq!(
        ctype(&get(&t, "/a/site/STYLE.CSS").await),
        "text/css; charset=utf-8"
    );
    // a page is a page: the same default title as `page.html` gets
    let page = get(&t, "/a/site/Page.HTML").await;
    assert_eq!(ctype(&page), "text/html; charset=utf-8");
    assert!(
        page.text().contains("<title>site</title>"),
        "{}",
        page.text()
    );
    // markdown is drawn, not sent as its source
    let notes = get(&t, "/a/site/Notes.MD").await;
    assert_eq!(ctype(&notes), "text/html; charset=utf-8");
    assert!(notes.text().contains("<h1>Title</h1>"), "{}", notes.text());
}

/// A video or a sound file of a static app had its type only when the server had moved it to S3; from the
/// server's own disk (every server without S3, and every small file) it came as a download.
#[tokio::test]
async fn sound_and_video_of_a_static_app_have_their_type_on_the_disk_too() {
    let t = setup();
    open_site(
        &t,
        &[
            ("index.html", "<video src=clip.mp4></video>"),
            ("clip.mp4", "v"),
            ("clip.webm", "v"),
            ("clip.MOV", "v"),
            ("song.mp3", "a"),
            ("voice.m4a", "a"),
            ("bell.wav", "a"),
            ("photo.avif", "p"),
        ],
    )
    .await;
    for (file, want) in [
        ("clip.mp4", "video/mp4"),
        ("clip.webm", "video/webm"),
        ("clip.MOV", "video/quicktime"),
        ("song.mp3", "audio/mpeg"),
        ("voice.m4a", "audio/mp4"),
        ("bell.wav", "audio/wav"),
        ("photo.avif", "image/avif"),
    ] {
        let r = get(&t, &format!("/a/site/{file}")).await;
        assert_eq!(r.status, 200, "{file}");
        assert_eq!(ctype(&r), want, "{file}");
        assert_eq!(r.headers["accept-ranges"], "bytes", "{file}");
    }
}

/// `/a/site/docs` answered the folder's index page under the address of the folder's parent: every relative
/// link, picture and style sheet of that page then pointed one folder too high.
#[tokio::test]
async fn a_folder_of_a_static_app_opens_with_its_slash() {
    let t = setup();
    open_site(
        &t,
        &[
            ("index.html", "<a href=docs>docs</a>"),
            ("docs/index.html", "<link rel=stylesheet href=look.css>docs"),
            ("docs/look.css", "body{}"),
            ("docs/deep one/index.md", "# Deep\n"),
            ("empty/readme.txt", "no index here"),
        ],
    )
    .await;
    let r = get(&t, "/a/site/docs").await;
    assert_eq!(r.status, 307, "{}", r.text());
    // relative: right under /a/<name>/, under a private app's secret address and on an app's own host name
    assert_eq!(r.headers["location"], "docs/");
    let r = get(&t, "/a/site/docs/").await;
    assert_eq!(r.status, 200);
    assert!(r.text().contains("look.css"));
    assert_eq!(get(&t, "/a/site/docs/look.css").await.status, 200);
    // a name that needs escaping in an address
    let r = get(&t, "/a/site/docs/deep%20one").await;
    assert_eq!(r.status, 307);
    assert_eq!(r.headers["location"], "deep%20one/");
    assert!(get(&t, "/a/site/docs/deep%20one/")
        .await
        .text()
        .contains("<h1>Deep</h1>"));
    // a folder with no index page is still nothing, with or without the slash
    assert_eq!(get(&t, "/a/site/empty").await.status, 404);
    assert_eq!(get(&t, "/a/site/empty/").await.status, 404);
    // a file is never sent on
    assert_eq!(get(&t, "/a/site/docs/look.css").await.status, 200);
}

/// contracts/publish-api.md: the frame for a preview picture "needs the `files` right". The server drew it for
/// every workspace.
#[tokio::test]
async fn the_preview_frame_needs_the_files_right() {
    let t = setup();
    let none = t
        .workspace(
            "A",
            json!({"files": false, "apps": true, "permanent": false, "public": false}),
        )
        .await;
    let r = t.api(&none, "GET", "/v1/preview-frame", vec![]).await;
    assert_eq!(r.status, 403, "{}", r.text());
    assert_eq!(r.json()["message"], "This workspace may not upload files.");
    let may = t.workspace("B", basic_rights()).await;
    let r = t.api(&may, "GET", "/v1/preview-frame", vec![]).await;
    assert_eq!(r.status, 200, "{}", r.text());
}
