//! Embedded pages and scripts, and the tiny markdown renderer for static apps.
use crate::util::esc;
use crate::State;
use axum::extract::State as St;
use axum::http::{header, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};

pub const FILE_HTML: &str = include_str!("../web/file.html");
pub const PORTAL_HTML: &str = include_str!("../web/portal.html");
pub const PORTAL_JS: &str = include_str!("../web/portal.js");
/// The piece reader (crypto.md, OPF2) comes first in the file page's script and in its service worker (ORCH-5321).
const FILE_JS: &str = concat!(
    include_str!("../web/pieces.js"),
    "\n",
    include_str!("../web/file.js")
);
const WORKER_JS: &str = concat!(
    include_str!("../web/pieces.js"),
    "\n",
    include_str!("../web/worker.js")
);
const LOOK_JS: &str = include_str!("../web/look.js");
const LOOK_DATA_JS: &str = include_str!("../web/look-data.js");
const FRAME_HTML: &str = include_str!("../web/frame.html");
const FRAME_JS: &str = include_str!("../web/frame.js");
const FAVICON_SVG: &str = include_str!("../web/favicon.svg");
const TOUCH_ICON: &[u8] = include_bytes!("../web/apple-touch-icon.png");
/// The two icon lines every orch publish page has (public and admin pages, same blue icon).
pub const ICON_LINKS: &str = "<link rel=\"icon\" href=\"/_/favicon.svg\" type=\"image/svg+xml\"><link rel=\"apple-touch-icon\" href=\"/_/apple-touch-icon.png\">";
/// CSP of the sandboxed preview frame (docs/publish.md "Previews"). The frame has an opaque origin
/// (sandbox="allow-scripts" without allow-same-origin), so the page's own scripts run but cannot reach the file
/// page, its #k= key, cookies or storage. https: is allowed so pages that use a CDN script, style or font work,
/// and frame-src https: so embedded maps and videos show (ORCH-4145; video players need the frame's own address,
/// `frame_host_csp`, ORCH-4147). The sandbox flags equal the iframe's in
/// web/file.js: popups (outside links open in a new tab), downloads and alert(); never same origin or top navigation.
pub const FRAME_CSP: &str = "default-src 'none'; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: https:; style-src 'unsafe-inline' blob: https:; img-src blob: data: https:; font-src blob: data: https:; media-src blob: data:; connect-src blob: data: https:; frame-src https:; form-action 'none'; base-uri 'self'; frame-ancestors 'self'; sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads allow-modals";
const STYLE_CSS: &str = concat!(
    include_str!("../../workspace/src/orch_ui/static/tokens.css"),
    "\n",
    include_str!("../web/style.css")
);
const ONBOARDING_SH: &str = include_str!("../onboarding/onboarding.sh");
const ONBOARDING_PS1: &str = include_str!("../onboarding/onboarding.ps1");

pub fn style() -> &'static str {
    STYLE_CSS
}

pub async fn file_js() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
        FILE_JS,
    )
}

/// GET /f/worker.js: the service worker of the file pages. Its place gives it `/f/` and nothing else on this origin;
/// a browser asks for it again on every visit, so a new version is never held back.
pub async fn worker_js() -> impl IntoResponse {
    (
        [
            (header::CONTENT_TYPE, "text/javascript; charset=utf-8"),
            (header::CACHE_CONTROL, "no-cache"),
            (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
            (
                header::CONTENT_SECURITY_POLICY,
                "default-src 'none'; connect-src 'self'",
            ),
        ],
        WORKER_JS,
    )
}

pub async fn look_js() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
        LOOK_JS,
    )
}

pub async fn look_data_js() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
        LOOK_DATA_JS,
    )
}

/// The frame script with the origin it takes the files from: "" on the public URL (the sandbox keeps the frame
/// opaque there; the frame checks only that the message comes from its parent window), the public origin on the
/// frame's own address (ORCH-4147). As a JSON string, `<` escaped, so it cannot end the inline script.
fn frame_script(parent: &str) -> String {
    let lit = serde_json::to_string(parent)
        .unwrap_or_else(|_| "\"\"".into())
        .replace('<', "\\u003c");
    FRAME_JS.replace("\"__PARENT_ORIGIN__\"", &lit)
}

fn frame_headers(r: &mut Response, csp: &str, referrer: &'static str) {
    let h = r.headers_mut();
    // a policy the header cannot carry blocks everything rather than nothing
    h.insert(
        "content-security-policy",
        HeaderValue::from_str(csp)
            .unwrap_or(HeaderValue::from_static("default-src 'none'; sandbox")),
    );
    h.insert("referrer-policy", HeaderValue::from_static(referrer));
    h.insert("cache-control", HeaderValue::from_static("no-store"));
    h.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
}

pub async fn frame_html() -> Response {
    let mut r = (
        [(header::CONTENT_TYPE, "text/html; charset=utf-8")],
        FRAME_HTML,
    )
        .into_response();
    frame_headers(&mut r, FRAME_CSP, "no-referrer");
    r
}

pub async fn frame_js() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
        frame_script(""),
    )
}

/// CSP of the frame on its own address (ORCH-4147). Like `FRAME_CSP`, but the sandbox adds allow-same-origin: the
/// frame's origin is the frame address, another origin than the file page, so embedded players get a real origin
/// while page code still cannot reach the file page, its #k= key, its cookies or storage. No 'self' in script-src
/// (the frame script is inline; the address serves no script a page could register as a service worker), and
/// only the public origin may frame it.
pub fn frame_host_csp(public_origin: &str) -> String {
    format!(
        "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' blob: https:; style-src 'unsafe-inline' blob: https:; img-src blob: data: https:; font-src blob: data: https:; media-src blob: data: https:; connect-src blob: data: https:; frame-src https:; form-action 'none'; base-uri 'self'; frame-ancestors {public_origin}; sandbox allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-downloads allow-modals"
    )
}

/// Everything the frame's own address answers (ORCH-4147): GET or HEAD of /_/frame.html with the frame script
/// inline, and a 404 for every other path, method or a service worker's fetch of its script. Each load clears what
/// the page before left there (cookies, storage, cache, service workers): one shared page cannot read another's.
/// None: the caller answers 404.
pub fn frame_host(st: &State, req: &axum::extract::Request) -> Option<Response> {
    let get = req.method() == axum::http::Method::GET || req.method() == axum::http::Method::HEAD;
    if !get || req.uri().path() != "/_/frame.html" || req.headers().contains_key("service-worker") {
        return None;
    }
    let origin = st.cfg.public_origin();
    let html = FRAME_HTML.replace(
        "<script src=\"/_/frame.js\"></script>",
        &format!("<script>{}</script>", frame_script(&origin)),
    );
    let mut r = ([(header::CONTENT_TYPE, "text/html; charset=utf-8")], html).into_response();
    frame_headers(
        &mut r,
        &frame_host_csp(&origin),
        "strict-origin-when-cross-origin",
    );
    // "cookies" clears the cookies of the frame's whole domain: only when that domain is the frame's alone, never
    // when the frame is a sub-domain of the public address's domain (it would clear the cookies of every sibling name)
    let clear = if st.cfg.frame_shares_domain() {
        "\"cache\", \"storage\""
    } else {
        "\"cache\", \"cookies\", \"storage\""
    };
    r.headers_mut()
        .insert("clear-site-data", HeaderValue::from_static(clear));
    Some(r)
}

pub async fn favicon_svg() -> impl IntoResponse {
    (
        [
            (header::CONTENT_TYPE, "image/svg+xml"),
            (header::CACHE_CONTROL, "public, max-age=86400"),
        ],
        FAVICON_SVG,
    )
}

pub async fn touch_icon() -> impl IntoResponse {
    (
        [
            (header::CONTENT_TYPE, "image/png"),
            (header::CACHE_CONTROL, "public, max-age=86400"),
        ],
        TOUCH_ICON,
    )
}

pub async fn style_css() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/css; charset=utf-8")],
        STYLE_CSS,
    )
}

fn script(st: &State, t: &str) -> String {
    t.replace("__PUBLISH_URL__", &st.cfg.public_url)
        .replace("__INSTALL_URL__", &st.cfg.install_url)
        .replace("__INSTALL_REF__", &st.cfg.install_ref)
}

pub async fn onboarding_sh(St(st): St<State>) -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/x-shellscript; charset=utf-8")],
        script(&st, ONBOARDING_SH),
    )
}

pub async fn onboarding_ps1(St(st): St<State>) -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/plain; charset=utf-8")],
        script(&st, ONBOARDING_PS1),
    )
}

/// The text between each pair of `mark`s goes through `inside`, the rest through `outside`. A mark without a
/// partner is text: one lone backtick or `**` never swallows the rest of the line.
fn paired(
    s: &str,
    mark: &str,
    inside: impl Fn(&str) -> String,
    outside: impl Fn(&str) -> String,
) -> String {
    let parts: Vec<&str> = s.split(mark).collect();
    // marks that have a partner: all of them, or all but the last
    let pairs = (parts.len() - 1) / 2 * 2;
    let mut out = String::new();
    for (i, part) in parts.iter().enumerate() {
        if i > pairs {
            out.push_str(mark);
        }
        if i % 2 == 1 && i <= pairs {
            out.push_str(&inside(part));
        } else {
            out.push_str(&outside(part));
        }
    }
    out
}

fn inline(s: &str) -> String {
    let bold = |t: &str| paired(t, "**", |b| format!("<strong>{b}</strong>"), links);
    paired(&esc(s), "`", |c| format!("<code>{c}</code>"), bold)
}

fn links(s: &str) -> String {
    let mut out = String::new();
    let mut rest = s;
    while let Some(a) = rest.find('[') {
        let after = &rest[a + 1..];
        if let Some(b) = after.find("](") {
            if let Some(c) = after[b + 2..].find(')') {
                let text = &after[..b];
                let url = &after[b + 2..b + 2 + c];
                out.push_str(&rest[..a]);
                if url.starts_with("http://")
                    || url.starts_with("https://")
                    || url.starts_with('/')
                    || url.starts_with('#')
                    || !url.contains(':')
                {
                    out.push_str(&format!("<a href=\"{url}\">{text}</a>"));
                } else {
                    out.push_str(text);
                }
                rest = &after[b + 2 + c + 1..];
                continue;
            }
        }
        out.push_str(&rest[..=a]);
        rest = after;
    }
    out.push_str(rest);
    out
}

/// The text of a numbered list item (`1. text`), else None.
fn numbered(t: &str) -> Option<&str> {
    let digits = t.bytes().take_while(u8::is_ascii_digit).count();
    if digits == 0 || digits > 9 {
        return None;
    }
    t[digits..].strip_prefix(". ")
}

/// A small subset of markdown: headings, bullet and numbered lists, code blocks, paragraphs, **bold**, `code`, links.
pub fn markdown_page(title: &str, md: &str) -> String {
    let mut body = String::new();
    // `list`: the list that is open, "ul" or "ol"
    let (mut in_code, mut list, mut para) = (false, None::<&str>, Vec::<String>::new());
    fn flush(body: &mut String, para: &mut Vec<String>) {
        if !para.is_empty() {
            body.push_str(&format!("<p>{}</p>\n", para.join(" ")));
            para.clear();
        }
    }
    fn close(body: &mut String, list: &mut Option<&str>) {
        if let Some(l) = list.take() {
            body.push_str(&format!("</{l}>\n"));
        }
    }
    for line in md.lines() {
        if line.trim_start().starts_with("```") {
            flush(&mut body, &mut para);
            close(&mut body, &mut list);
            body.push_str(if in_code { "</pre>\n" } else { "<pre>" });
            in_code = !in_code;
            continue;
        }
        if in_code {
            body.push_str(&esc(line));
            body.push('\n');
            continue;
        }
        let t = line.trim();
        let bullet = t.strip_prefix("- ").or_else(|| t.strip_prefix("* "));
        let item = bullet
            .map(|i| ("ul", i))
            .or_else(|| numbered(t).map(|i| ("ol", i)));
        if let Some((kind, i)) = item {
            flush(&mut body, &mut para);
            if list != Some(kind) {
                close(&mut body, &mut list);
                body.push_str(&format!("<{kind}>\n"));
                list = Some(kind);
            }
            body.push_str(&format!("<li>{}</li>\n", inline(i)));
            continue;
        }
        close(&mut body, &mut list);
        let level = t.chars().take_while(|c| *c == '#').count();
        if (1..=6).contains(&level) && t[level..].starts_with(' ') {
            flush(&mut body, &mut para);
            body.push_str(&format!(
                "<h{level}>{}</h{level}>\n",
                inline(t[level..].trim())
            ));
        } else if t.is_empty() {
            flush(&mut body, &mut para);
        } else {
            para.push(inline(t));
        }
    }
    flush(&mut body, &mut para);
    close(&mut body, &mut list);
    if in_code {
        body.push_str("</pre>\n");
    }
    format!(
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>{}</title><link rel=\"stylesheet\" href=\"/_/style.css\"></head><body class=\"public\"><div class=\"shell\"><main class=\"content\"><article class=\"card pad\">{body}</article></main></div></body></html>",
        esc(title)
    )
}

const LOGO: &str = r##"<svg viewBox="0 0 64 64" aria-hidden="true"><circle cx="32" cy="32" r="20" fill="none" stroke="var(--text)" stroke-width="6"/><circle cx="32" cy="32" r="6" class="brand-dot"/><circle cx="47" cy="17" r="7" class="brand-dot" stroke="var(--sidebar)" stroke-width="3"/></svg>"##;

/// Icon names: "lock", "offline", "clock", "link". Inline SVG, also used by file.js.
pub fn icon(name: &str) -> &'static str {
    match name {
        "lock" => {
            r#"<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>"#
        }
        "offline" => {
            r#"<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v8"/><path d="M6.3 6.7a8 8 0 1 0 11.4 0"/></svg>"#
        }
        "clock" => {
            r#"<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/></svg>"#
        }
        _ => {
            r#"<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/></svg>"#
        }
    }
}

/// A small dark card page (errors and states). `retry` adds a "Try again" button that reloads the page.
pub fn notice(status: u16, icon_name: &str, title: &str, msg: &str, retry: bool) -> Response {
    let button = if retry {
        "<a class=\"button primary\" href=\"\">Try again</a>"
    } else {
        ""
    };
    card_page(status, icon_name, title, msg, button, "Made with orch.")
}

/// The card page; `extra` and `note` are trusted HTML (callers escape what they put in).
fn card_page(
    status: u16,
    icon_name: &str,
    title: &str,
    msg: &str,
    extra: &str,
    note: &str,
) -> Response {
    let html = format!(
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><meta name=\"color-scheme\" content=\"dark\"><meta name=\"referrer\" content=\"no-referrer\"><title>{t} · orch</title>{ICON_LINKS}<link rel=\"stylesheet\" href=\"/_/style.css\"></head><body class=\"public\"><div class=\"shell\"><main class=\"content\"><header class=\"public-brand\"><a class=\"brand\" href=\"/\">{LOGO}orch</a></header><section class=\"card public-card\"><div class=\"file-icon\">{ic}</div><h1>{t}</h1><p>{m}</p>{extra}</section><p class=\"public-note\">{note}</p></main></div></body></html>",
        t = esc(title),
        m = esc(msg),
        ic = icon(icon_name),
    );
    let mut r = (
        StatusCode::from_u16(status).unwrap(),
        [(header::CONTENT_TYPE, "text/html; charset=utf-8")],
        html.clone(),
    )
        .into_response();
    r.extensions_mut().insert(CardPage(html));
    let h = r.headers_mut();
    h.insert("x-frame-options", HeaderValue::from_static("DENY"));
    h.insert("referrer-policy", HeaderValue::from_static("no-referrer"));
    h.insert("cache-control", HeaderValue::from_static("no-store"));
    h.insert(
        "content-security-policy",
        HeaderValue::from_static(crate::files::CSP),
    );
    r
}

/// Marks a card page, so `on_app_host` knows it from an app's own answer.
#[derive(Clone)]
struct CardPage(String);

const SHEET_LINK: &str = "href=\"/_/style.css\"";

/// A card page shown on an app's own host name: every path there belongs to the app, `/_/style.css` too, so the page
/// takes its sheet from the publish address, and its CSP names that one file (ORCH-5025). Other answers pass as is.
pub fn on_app_host(st: &State, mut r: Response) -> Response {
    let Some(CardPage(html)) = r.extensions_mut().remove::<CardPage>() else {
        return r;
    };
    let sheet = format!("{}/_/style.css", st.cfg.public_origin());
    let csp = crate::files::CSP.replace("style-src 'self'", &format!("style-src {sheet}"));
    let Ok(csp) = HeaderValue::from_str(&csp) else {
        return r;
    };
    let h = r.headers_mut();
    h.insert("content-security-policy", csp);
    h.remove(header::CONTENT_LENGTH);
    *r.body_mut() = html
        .replacen(SHEET_LINK, &format!("href=\"{sheet}\""), 1)
        .into();
    r
}

/// Where "Get orch on GitHub" on the start page leads.
pub const ORCH_REPO_URL: &str = "https://github.com/severinlindenmann/orch";

/// The bare address: say what this is, what orch is, where to get your own, and who runs this server
/// (only when the operator settings are filled in).
pub async fn root(St(st): St<State>) -> Response {
    let c = &st.cfg;
    let extra = format!(
        "<p class=\"public-pitch\">orch gives your AI helpers a shared to-do list and a private way to reach you. You can run your own.</p><a class=\"button primary\" href=\"{ORCH_REPO_URL}\" rel=\"noopener\">Get orch on GitHub</a>"
    );
    let note = match c.operator_name.as_deref() {
        Some(name) => {
            let who = match c.operator_url.as_deref() {
                Some(u) => format!("<a href=\"{}\" rel=\"noopener\">{}</a>", esc(u), esc(name)),
                None => esc(name),
            };
            let role = c
                .operator_role
                .as_deref()
                .map(|r| format!(", {}", esc(r)))
                .unwrap_or_default();
            format!("This server is run by {who}{role}")
        }
        None => "Made with orch.".to_string(),
    };
    card_page(
        404,
        "link",
        "This is a private orch server",
        "Links you were sent open their page directly.",
        &extra,
        &note,
    )
}

/// Anything that is not a route: root, wrong links.
pub async fn not_found() -> Response {
    notice(
        404,
        "link",
        "This page isn\u{2019}t available",
        "Check the link or ask the sender for a new one.",
        false,
    )
}
