//! The weekly teaser mail (docs/api.md, "Weekly teaser mail").
//!
//! The laptop writes a draft (`mail/<ISO week>/mail.json` + `<lang>.md` + `map.png`, skill `mini-mail`) and
//! sends it with `POST api/mail/send`. The server then mails every reader who gets teasers, one per second, in
//! their own language, each once per draft. Every mail carries a personal link (30 days, one use: it signs the
//! reader in for the usual session time and opens the day) and an unsubscribe link (also as one-click
//! List-Unsubscribe). No tracking pixel, no counters: the log only says sent or failed.
//!
//! Images in the mail cannot sign in, so the chosen photo and the map get their own public addresses that
//! cannot be guessed (`api/mail/img/<hmac>.jpg`), and only for a photo a signed-in reader may see anyway.
use crate::api::{json, need};
use crate::auth::{allowed, clean_name, finish, guests, link_base, norm_email, Allow};
use crate::mail::{Mail, LOG_FROM};
use crate::util::{atomic_write, now_secs, random_bytes, safe_name, sha_hex};
use crate::{err, App, Res, Q, S};
use axum::extract::{Path, Query, State};
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::sync::Arc;

pub const LINK_DAYS: i64 = 30;
const MAX_TEXT: usize = 20_000;
const MAX_LANGS: usize = 12;
const MAX_MAP: usize = 4 << 20;
const MAX_TEST_TO: usize = 5;

pub const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS mail_sends(id INTEGER PRIMARY KEY, week TEXT NOT NULL, email TEXT NOT NULL, name TEXT NOT NULL, lang TEXT NOT NULL, status TEXT NOT NULL, error TEXT, ts INTEGER NOT NULL, link_hash TEXT UNIQUE, link_expires INTEGER, link_used INTEGER NOT NULL DEFAULT 0, unsub_hash TEXT UNIQUE, UNIQUE(week, email));
";

fn columns(db: &rusqlite::Connection, table: &str) -> Result<Vec<String>, String> {
    db.prepare(&format!("PRAGMA table_info({table})")).and_then(|mut st| st.query_map([], |r| r.get::<_, String>(1)).map(|it| it.flatten().collect())).map_err(|e| e.to_string())
}

/// readers.lang (NULL = not known), readers.mail (weekly | off), signin_codes.lang, the send log.
pub fn migrate(db: &rusqlite::Connection) -> Result<(), String> {
    db.execute_batch(SCHEMA).map_err(|e| e.to_string())?;
    let r = columns(db, "readers")?;
    if !r.iter().any(|c| c == "lang") {
        db.execute_batch("ALTER TABLE readers ADD COLUMN lang TEXT;").map_err(|e| e.to_string())?;
    }
    if !r.iter().any(|c| c == "mail") {
        db.execute_batch("ALTER TABLE readers ADD COLUMN mail TEXT NOT NULL DEFAULT 'weekly';").map_err(|e| e.to_string())?;
    }
    let sc = columns(db, "signin_codes")?;
    if !sc.is_empty() && !sc.iter().any(|c| c == "lang") {
        db.execute_batch("ALTER TABLE signin_codes ADD COLUMN lang TEXT;").map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// A language code as stored: two lowercase letters, else None.
pub fn clean_lang(v: &Value) -> Option<String> {
    let l = v.as_str()?.trim().to_lowercase();
    let l = l.split(['-', '_']).next().unwrap_or("").to_string();
    (l.len() == 2 && l.chars().all(|c| c.is_ascii_lowercase())).then_some(l)
}

pub fn valid_week(w: &str) -> bool {
    let b = w.as_bytes();
    b.len() == 8 && b[..4].iter().all(u8::is_ascii_digit) && &b[4..6] == b"-W" && b[6..].iter().all(u8::is_ascii_digit)
}

// ---------- the draft texts ----------

/// One language of a draft, from `<lang>.md`:
///
/// ```text
/// subject: Woche 2: Phuket – Kochkurs, Kajak und viel Pool
/// title: Kochkurs, Kajak und viel Pool
/// header: Woche 2 · 1.–7. Sept. 2025
/// button: Phang-Nga-Bucht
/// caption: Im Kajak vor de Kalkfelse, Phang-Nga-Bucht
/// stats: 7 Tage · 52 Fotos · jetzt in Kata Beach
/// signature: Sevi und Viki
/// translated: yes
/// ---
/// The two sentences.
/// ```
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Text {
    /// the inbox subject
    pub subject: String,
    /// the heading in the mail (short; the week and dates are in `header`). Empty: the subject.
    pub title: String,
    pub header: String,
    pub button: String,
    pub caption: String,
    pub stats: String,
    pub signature: String,
    /// written by the skill in a language the days do not have; shown as such in the preview
    pub translated: bool,
    pub text: String,
}

pub fn parse_text(s: &str) -> Text {
    let mut t = Text::default();
    let mut lines = s.lines();
    let mut body = vec![];
    for l in lines.by_ref() {
        if l.trim() == "---" {
            break;
        }
        if let Some((k, v)) = l.split_once(':') {
            let v = v.trim().to_string();
            match k.trim().to_lowercase().as_str() {
                "subject" => t.subject = v,
                "title" => t.title = v,
                "header" => t.header = v,
                "button" => t.button = v,
                "caption" => t.caption = v,
                "stats" => t.stats = v,
                "signature" => t.signature = v,
                "translated" => t.translated = matches!(v.to_lowercase().as_str(), "yes" | "true" | "ja" | "1"),
                _ => body.push(l), // not a known key: it is text (a file without the --- line)
            }
        } else if !l.trim().is_empty() {
            body.push(l);
        }
    }
    body.extend(lines);
    t.text = body.join("\n").trim().to_string();
    t
}

/// The fixed words of the mail per language (from the draft at :8792/mail/). Others fall back to English.
struct Words {
    hi: &'static str,
    open: &'static str,
    week: &'static str,
    why: &'static str,
    stop: &'static str,
    read_in: &'static str,
    map: &'static str,
    route: &'static str,
}

fn words(lang: &str) -> Words {
    match lang {
        "de" => Words {
            hi: "Hoi {name},",
            open: "Zum Tag:",
            week: "Alli Täg vo dere Wuche",
            why: "Du bechunsch das, will du bi {site} mitlisisch. De Chnopf meldet dich direkt a, nur für dich, 30 Tag gültig.",
            stop: "Kei Wuche-Teaser meh",
            read_in: "Auf Deutsch lesen",
            map: "Karte",
            route: "Unterwegs diese Woche",
        },
        "hu" => Words {
            hi: "Szia {name},",
            open: "Ugrás a naphoz:",
            week: "A hét összes napja",
            why: "Azért kapod, mert követed {site} útját. A gomb közvetlenül bejelentkeztet, csak téged, 30 napig érvényes.",
            stop: "Nem kérek több heti levelet",
            read_in: "Olvasd magyarul",
            map: "Térkép",
            route: "A heti útvonal",
        },
        _ => Words {
            hi: "Hi {name},",
            open: "Open the day:",
            week: "All days of this week",
            why: "You get this because you follow {site}. The button signs you in directly, just for you, valid for 30 days.",
            stop: "No more weekly teasers",
            read_in: "Read in English",
            map: "Map",
            route: "This week's route",
        },
    }
}

fn esc(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;")
}

/// Everything one mail needs.
pub struct Ctx<'a> {
    pub lang: &'a str,
    pub name: &'a str,
    /// config.json title, e.g. "Sevi + Viki"
    pub site: &'a str,
    pub t: &'a Text,
    pub map_url: Option<&'a str>,
    /// the map's credit line ("© OpenStreetMap"), shown small under it
    pub map_credit: Option<&'a str>,
    pub photo_url: Option<&'a str>,
    pub day_url: &'a str,
    pub week_url: &'a str,
    /// the reader's own settings page (stop teasers, change language); `&lang=xx` is added per language
    pub prefs_url: &'a str,
    /// the other languages this draft has
    pub others: Vec<String>,
}

const FONT: &str = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif";

/// The colours of docs/DESIGN.md: (light, dark).
const PAGE: (&str, &str) = ("#f1f3f5", "#0f1115");
const CARD: (&str, &str) = ("#ffffff", "#161920");
const INK: (&str, &str) = ("#16181d", "#e9ecf1");
const STONE: (&str, &str) = ("#626772", "#969ca8");
const RULE: (&str, &str) = ("#e6e8ec", "#23262d");
const CTA: (&str, &str) = ("#d13b2e", "#ff6b5a");
const CTA_INK: (&str, &str) = ("#ffffff", "#16181d");

/// Inline font properties, written out one by one (Outlook drops the `font:` shorthand's line height).
fn font(size: u32, line: u32, weight: u32, colour: &str) -> String {
    format!("font-family:{FONT};font-size:{size}px;line-height:{line}px;font-weight:{weight};color:{colour}")
}

/// The inbox preview: whole words up to about 110 characters, then filler so the mail's first words do not follow.
fn preheader(t: &Text) -> String {
    let full = format!("{} · {}", t.header, t.text.replace('\n', " "));
    let mut out = String::new();
    for w in full.split_whitespace() {
        if out.chars().count() + w.chars().count() + 1 > 110 {
            out.push('…');
            break;
        }
        if !out.is_empty() {
            out.push(' ');
        }
        out.push_str(w);
    }
    esc(&out) + &"&#847;&zwnj;&nbsp;".repeat(40)
}

/// The map credit with its required links (the text itself is escaped; only the known names become links).
fn credit_html(credit: &str, link_style: &str) -> String {
    let mut h = esc(credit);
    for (name, url) in [("OpenStreetMap contributors", "https://www.openstreetmap.org/copyright"), ("CARTO", "https://carto.com/attribution/")] {
        if let Some(i) = h.find(name) {
            h = format!(r#"{}<a href="{url}" class="mut" style="{link_style}">{name}</a>{}"#, &h[..i], &h[i + name.len()..]);
        } else if name.starts_with("OpenStreetMap") && h.contains("OpenStreetMap") {
            h = h.replacen("OpenStreetMap", &format!(r#"<a href="{url}" class="mut" style="{link_style}">OpenStreetMap</a>"#), 1);
        }
    }
    h
}

/// (subject, html, text). A letter first: greeting, heading, the two sentences and the button, then the photo,
/// then where we are (map, stops, credit). Tables and inline styles, 600 px with a fixed wrapper for Outlook,
/// full width on a phone, light with a dark mode where the mail program has one; never a tracking pixel.
pub fn render(c: &Ctx) -> (String, String, String) {
    let w = words(c.lang);
    let t = c.t;
    let title = if t.title.is_empty() { &t.subject } else { &t.title };
    let hi = w.hi.replace("{name}", c.name.trim());
    let hi = if c.name.trim().is_empty() { hi.replace(" ,", ",").replace("  ", " ") } else { hi };
    let why = w.why.replace("{site}", c.site);
    let sep = if c.prefs_url.contains('?') { '&' } else { '?' };
    let others: Vec<(String, &str)> = c.others.iter().filter(|l| *l != c.lang).map(|l| (format!("{}{sep}lang={l}", c.prefs_url), words(l).read_in)).collect();
    let btn = if t.button.is_empty() { w.open.trim_end_matches(':').to_string() } else { format!("{} {}", w.open, t.button) };
    let cell = |pad: &str| format!(r#"class="pad card" bgcolor="{bg}" style="padding:{pad};background-color:{bg}""#, bg = CARD.0);
    let link = format!("color:{};text-decoration:underline", STONE.0);
    let mut h = String::with_capacity(12000);
    h += &format!(
        r#"<!doctype html>
<html lang="{lang}" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting"><meta name="color-scheme" content="light dark"><meta name="supported-color-schemes" content="light dark">
<title>{subj}</title>
<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml></noscript><style>body,table,td,p,a,h1{{font-family:'Segoe UI',Arial,sans-serif!important}}</style><![endif]-->
<style>
 body{{margin:0;padding:0;background-color:{p0}}}
 @media (prefers-color-scheme:dark){{
  .bg{{background-color:{p1}!important}} .card{{background-color:{c1}!important}} .ink{{color:{i1}!important}}
  .mut{{color:{s1}!important}} .rule{{border-color:{r1}!important}} .btn{{background-color:{b1}!important;color:{bi1}!important;border-color:{b1}!important}}
 }}
 [data-ogsc] .ink{{color:{i1}!important}} [data-ogsc] .mut{{color:{s1}!important}} [data-ogsb] .bg{{background-color:{p1}!important}} [data-ogsb] .card{{background-color:{c1}!important}} [data-ogsc] .rule{{border-color:{r1}!important}}
 @media screen and (max-width:620px){{ .outer{{padding:0!important}} .shell{{border-radius:0!important}} .pad{{padding-left:20px!important;padding-right:20px!important}} }}
</style></head>
<body class="bg" style="margin:0;padding:0;background-color:{p0}">
<div style="display:none;mso-hide:all;max-height:0;max-width:0;overflow:hidden;opacity:0;font-size:1px;line-height:1px;color:{p0}">{pre}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" class="bg" bgcolor="{p0}" style="width:100%;background-color:{p0};mso-table-lspace:0pt;mso-table-rspace:0pt"><tr><td align="center" class="outer" style="padding:24px 0">
<!--[if mso]><table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" class="card shell" bgcolor="{c0}" style="width:100%;max-width:600px;background-color:{c0};border-radius:10px;mso-table-lspace:0pt;mso-table-rspace:0pt">
 <tr><td {head_cell}>
   <p class="ink" style="margin:0;{site_f}">{site}</p>
   <p class="mut" style="margin:2px 0 0;{head_f}">{header}</p></td></tr>
 <tr><td {story_cell}>
   <p class="ink" style="margin:0 0 12px;{body_f}">{hi}</p>
   <h1 class="ink" style="margin:0 0 12px;{h1_f}">{title}</h1>
   <p class="ink" style="margin:0;{text_f}">{text}</p></td></tr>
 <tr><td {cta_cell}>
   <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="mso-table-lspace:0pt;mso-table-rspace:0pt"><tr><td class="btn" bgcolor="{b0}" style="background-color:{b0};border-radius:8px;mso-padding-alt:12px 20px">
   <a href="{day}" class="btn" style="display:inline-block;background-color:{b0};border:1px solid {b0};border-radius:8px;padding:12px 20px;{btn_f};text-decoration:none">{btn}</a></td></tr></table>
   <p style="margin:14px 0 0;{week_f}"><a href="{week}" class="ink" style="color:{i0};text-decoration:underline">{weekw}</a></p></td></tr>
"#,
        lang = esc(c.lang),
        subj = esc(&t.subject),
        pre = preheader(t),
        p0 = PAGE.0, p1 = PAGE.1, c0 = CARD.0, c1 = CARD.1, i0 = INK.0, i1 = INK.1, s1 = STONE.1, r1 = RULE.1, b0 = CTA.0, b1 = CTA.1, bi1 = CTA_INK.1,
        head_cell = cell("28px 32px 0"),
        story_cell = cell("24px 32px 0"),
        cta_cell = cell("20px 32px 0"),
        site_f = font(15, 21, 600, INK.0),
        head_f = font(13, 19, 400, STONE.0),
        body_f = font(16, 24, 400, INK.0),
        h1_f = font(24, 30, 700, INK.0),
        text_f = font(16, 26, 400, INK.0),
        btn_f = font(16, 22, 600, CTA_INK.0),
        week_f = font(15, 22, 400, INK.0),
        site = esc(c.site),
        header = esc(&t.header),
        hi = esc(&hi),
        title = esc(title),
        text = esc(&t.text).replace('\n', "<br>"),
        day = esc(c.day_url),
        btn = esc(&btn),
        week = esc(c.week_url),
        weekw = esc(w.week),
    );
    if let Some(p) = c.photo_url {
        h += &format!(
            r#" <tr><td {cell}><a href="{day}" style="text-decoration:none"><img src="{p}" width="536" alt="{cap}" style="display:block;width:100%;max-width:536px;height:auto;border:0;border-radius:8px;background-color:{rule}"></a>
   {capp}</td></tr>
"#,
            cell = cell("28px 32px 0"),
            day = esc(c.day_url),
            p = esc(p),
            cap = esc(&t.caption),
            rule = RULE.0,
            capp = if t.caption.is_empty() { String::new() } else { format!(r#"<p class="mut" style="margin:8px 0 0;{}">{}</p>"#, font(13, 20, 400, STONE.0), esc(&t.caption)) },
        );
    }
    if let Some(m) = c.map_url {
        let alt = if t.stats.is_empty() { format!("{}: {}", w.map, t.button) } else { format!("{}: {}", w.map, t.stats) };
        h += &format!(
            r#" <tr><td {cell}>
   <p class="mut" style="margin:0 0 10px;{label_f}"><span class="ink" style="color:{i0};font-weight:600">{route}</span>{stats}</p>
   <a href="{week}" style="text-decoration:none"><img src="{m}" width="536" alt="{alt}" style="display:block;width:100%;max-width:536px;height:auto;border:0;border-radius:8px;background-color:{rule}"></a>
   {credit}</td></tr>
"#,
            cell = cell("32px 32px 0"),
            label_f = font(13, 19, 400, STONE.0),
            i0 = INK.0,
            route = esc(w.route),
            stats = if t.stats.is_empty() { String::new() } else { format!(" · {}", esc(&t.stats)) },
            week = esc(c.week_url),
            m = esc(m),
            alt = esc(&alt),
            rule = RULE.0,
            credit = match c.map_credit.filter(|c| !c.is_empty()) {
                Some(cr) => format!(r#"<p class="mut" style="margin:6px 0 0;{}">{}</p>"#, font(12, 18, 400, STONE.0), credit_html(cr, &link)),
                None => String::new(),
            },
        );
    } else if !t.stats.is_empty() {
        h += &format!(r#" <tr><td {}><p class="mut" style="margin:0;{}">{}</p></td></tr>
"#, cell("24px 32px 0"), font(14, 20, 400, STONE.0), esc(&t.stats));
    }
    h += &format!(
        r#" <tr><td {sig_cell}><p class="ink" style="margin:0;{sig_f}">{sig}</p></td></tr>
 <tr><td class="pad card rule" bgcolor="{c0}" style="padding:20px 32px 24px;background-color:{c0};border-top:1px solid {r0}">
   <p class="mut" style="margin:0;{foot_f}">{why}</p>
   <p class="mut" style="margin:12px 0 0;{foot_f}"><a href="{prefs}" class="mut" style="{link}">{stop}</a></p>"#,
        sig_cell = cell("28px 32px 28px"),
        sig_f = font(16, 24, 400, INK.0),
        sig = esc(&t.signature),
        c0 = CARD.0,
        r0 = RULE.0,
        foot_f = font(13, 20, 400, STONE.0),
        why = esc(&why),
        prefs = esc(c.prefs_url),
        link = link,
        stop = esc(w.stop),
    );
    if !others.is_empty() {
        h += &format!(
            r#"
   <p class="mut" style="margin:8px 0 0;{}">{}</p>"#,
            font(13, 20, 400, STONE.0),
            others.iter().map(|(u, l)| format!(r#"<a href="{}" class="mut" style="{link}">{}</a>"#, esc(u), esc(l))).collect::<Vec<_>>().join(" &nbsp;·&nbsp; ")
        );
    }
    h += "</td></tr>\n</table>\n<!--[if mso]></td></tr></table><![endif]-->\n</td></tr></table></body></html>\n";

    let mut x = format!("{hi}\n\n{title}\n\n{}\n\n{btn}\n{}\n\n{}:\n{}\n", t.text, c.day_url, w.week, c.week_url);
    if !t.caption.is_empty() {
        x += &format!("\n{}\n", t.caption);
    }
    if !t.stats.is_empty() {
        x += &format!("\n{}: {}\n", w.route, t.stats);
    }
    x += &format!("\n{}\n\n-- \n{why}\n{}: {}\n", t.signature, w.stop, c.prefs_url);
    for (u, l) in &others {
        x += &format!("{l}: {u}\n");
    }
    (t.subject.clone(), h, x)
}

// ---------- who gets it ----------

#[derive(Clone, Debug, PartialEq)]
pub struct Recipient {
    pub email: String,
    pub name: String,
    pub lang: String,
}

/// The language a reader gets: their own if the draft has it, else English, else German, else the first.
pub fn pick_lang(want: Option<&str>, have: &[String]) -> Option<String> {
    let has = |l: &str| have.iter().any(|h| h == l);
    want.filter(|w| has(w)).or_else(|| ["en", "de"].into_iter().find(|l| has(l))).map(String::from).or_else(|| have.first().cloned())
}

/// Every active reader and invited address whose teaser setting is not `off`, sorted by e-mail.
pub fn recipients(app: &App, db: &rusqlite::Connection) -> Result<Vec<(String, String, Option<String>)>, String> {
    let mut out: BTreeMap<String, (String, Option<String>, bool)> = BTreeMap::new();
    let mut st = db.prepare("SELECT email, name, status, lang, mail FROM readers").map_err(|e| e.to_string())?;
    let rows = st
        .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get::<_, String>(2)?, r.get::<_, Option<String>>(3)?, r.get::<_, String>(4)?)))
        .map_err(|e| e.to_string())?;
    for r in rows.flatten() {
        // pending (asked, not let in) and removed readers never get one
        let ok = r.2 == "active" && r.4 != "off" && allowed(app, db, &r.0) == Allow::Yes;
        out.insert(r.0, (r.1, r.3, ok));
    }
    for (email, name) in guests(app) {
        out.entry(email).or_insert((name, None, true));
    }
    Ok(out.into_iter().filter(|(_, v)| v.2).map(|(e, v)| (e, v.0, v.1)).collect())
}

// ---------- the job ----------

#[derive(Clone, Debug, Default)]
pub struct Job {
    pub week: String,
    pub test: bool,
    pub total: usize,
    pub done: usize,
    pub failed: usize,
    pub running: bool,
    pub cancel: bool,
    pub started: i64,
    pub finished: Option<i64>,
}

impl Job {
    fn to_json(&self) -> Value {
        json!({"week": self.week, "test": self.test, "total": self.total, "done": self.done, "failed": self.failed,
               "running": self.running, "cancelled": self.cancel, "started": self.started, "finished": self.finished})
    }
}

/// What the server keeps of a draft: `$DATA_DIR/mail/<week>/draft.json`.
fn draft_file(app: &App, week: &str) -> std::path::PathBuf {
    app.data.join("mail").join(week).join("draft.json")
}

fn img_dir(app: &App) -> std::path::PathBuf {
    app.data.join("mail-img")
}

/// An address for a mail image that nobody can guess without the server's secret; the same bytes give the same name.
fn img_name(app: &App, week: &str, bytes: &[u8], ext: &str) -> String {
    use hmac::{Hmac, Mac};
    let mut m = Hmac::<sha2::Sha256>::new_from_slice(&app.secret).unwrap();
    m.update(format!("mailimg|{week}|{}", sha_hex(bytes)).as_bytes());
    format!("{}.{ext}", &hex::encode(m.finalize().into_bytes())[..40])
}

/// The photo as the mail shows it: 3:2, 1072×715 (536×357 in the mail). A portrait photo keeps its upper part
/// (faces), a very wide one its middle.
pub fn mail_photo(src: &[u8]) -> Result<Vec<u8>, String> {
    let upright = crate::media::resize_jpeg(src, 2000)?;
    let img = image::load_from_memory(&upright).map_err(|e| e.to_string())?.to_rgb8();
    let (w, h) = (img.width(), img.height());
    let want_h = (w as f64 * 2.0 / 3.0).round() as u32;
    let (x, y, cw, ch) = if h > want_h {
        (0, ((h - want_h) as f64 * 0.3).round() as u32, w, want_h)
    } else {
        let want_w = (h as f64 * 1.5).round() as u32;
        ((w.saturating_sub(want_w)) / 2, 0, want_w.min(w), h)
    };
    let crop = image::imageops::crop_imm(&img, x, y, cw, ch).to_image();
    let out = image::imageops::resize(&crop, 1072, 715, image::imageops::FilterType::CatmullRom);
    let mut b = vec![];
    image::codecs::jpeg::JpegEncoder::new_with_quality(&mut b, 82).encode_image(&out).map_err(|e| e.to_string())?;
    Ok(b)
}

fn check_photo(app: &App, trip: &str, photo: &str) -> Result<(), String> {
    let t = app.trip(trip).ok_or("no such trip")?;
    let g: Value = serde_json::from_str(&t.guest_json).map_err(|e| e.to_string())?;
    let ok = g["entries"].as_array().into_iter().flatten().flat_map(|e| e["media"].as_array().cloned().unwrap_or_default()).any(|m| m["src"] == photo && m["type"] == "image");
    if ok { Ok(()) } else { Err("photo: not a published photo of this trip (only what signed-in readers can see may go into a mail)".into()) }
}

fn decode_b64(s: &str) -> Result<Vec<u8>, String> {
    use base64::Engine;
    let s = s.split_once(",").filter(|(p, _)| p.starts_with("data:")).map(|(_, b)| b).unwrap_or(s);
    base64::engine::general_purpose::STANDARD.decode(s.trim()).map_err(|e| format!("map: not base64 ({e})"))
}

/// Checks the draft, keeps it and its two images. Blocking.
fn store_draft(app: &App, b: &Value) -> Result<Value, (u16, String)> {
    let bad = |m: &str| (400u16, m.to_string());
    let week = b["week"].as_str().filter(|w| valid_week(w)).ok_or_else(|| bad("week: like 2025-W36"))?.to_string();
    let m = &b["mail"];
    let trip = m["trip"].as_str().filter(|t| safe_name(t)).ok_or_else(|| bad("mail.trip is required"))?.to_string();
    let td = app.trip(&trip).ok_or((404, "no such trip".into()))?;
    let day = m["day"].as_str().ok_or_else(|| bad("mail.day (the entry id of the day the button opens) is required"))?.to_string();
    if !td.day_ids.contains(&day) {
        return Err((400, format!("mail.day: {day} is not a published day of {trip}")));
    }
    let texts = b["texts"].as_object().ok_or_else(|| bad("texts: {\"de\": \"<de.md>\", …} is required"))?;
    if texts.is_empty() || texts.len() > MAX_LANGS {
        return Err(bad("texts: 1 to 12 languages"));
    }
    let mut parsed = serde_json::Map::new();
    for (l, v) in texts {
        let l2 = clean_lang(&json!(l)).filter(|x| x == l).ok_or_else(|| bad(&format!("texts: {l} is not a language code")))?;
        let s = v.as_str().filter(|s| s.len() <= MAX_TEXT).ok_or_else(|| bad("texts: each one a string of at most 20000 bytes"))?;
        let t = parse_text(s);
        if t.subject.is_empty() || t.text.is_empty() {
            return Err(bad(&format!("texts.{l2}: subject and text are required")));
        }
        parsed.insert(l2, json!(s));
    }
    let mut images = json!({"photo": null, "map": null});
    std::fs::create_dir_all(img_dir(app)).map_err(|e| (500, e.to_string()))?;
    if let Some(p) = m["photo"].as_str().filter(|p| !p.is_empty()) {
        check_photo(app, &trip, p).map_err(|e| (400, e))?;
        let rel = p.strip_prefix("media/").unwrap_or(p);
        let parts: Vec<&str> = rel.split('/').collect();
        if parts.len() != 3 || crate::util::safe_parts(rel).is_none() {
            return Err(bad("photo: media/<trip>/<day>/<file>"));
        }
        let src = std::fs::read(app.content.join("trips").join(parts[0]).join("media").join(parts[1]).join(parts[2])).map_err(|_| (404, "photo file missing".into()))?;
        let jpg = mail_photo(&src).map_err(|e| (415, format!("photo: {e}")))?;
        let name = img_name(app, &week, &jpg, "jpg");
        atomic_write(&img_dir(app).join(&name), &jpg).map_err(|e| (500, e.to_string()))?;
        images["photo"] = json!(name);
    }
    if let Some(s) = b["map"].as_str().filter(|s| !s.is_empty()) {
        let png = decode_b64(s).map_err(|e| (400, e))?;
        let ext = if png.starts_with(b"\x89PNG\r\n\x1a\n") { "png" } else if png.starts_with(b"\xff\xd8\xff") { "jpg" } else { "" };
        if png.len() > MAX_MAP || ext.is_empty() {
            return Err(bad("map: a PNG or JPEG of at most 4 MB"));
        }
        let name = img_name(app, &week, &png, ext);
        atomic_write(&img_dir(app).join(&name), &png).map_err(|e| (500, e.to_string()))?;
        images["map"] = json!(name);
    }
    let credit = m["mapCredit"].as_str().map(|c| c.chars().take(120).collect::<String>());
    let d = json!({"week": week, "trip": trip, "day": day, "from": m["from"], "to": m["to"], "mapCredit": credit, "texts": parsed, "images": images, "stored": now_secs()});
    atomic_write(&draft_file(app, &week), serde_json::to_string_pretty(&d).unwrap().as_bytes()).map_err(|e| (500, e.to_string()))?;
    Ok(d)
}

fn load_draft(app: &App, week: &str) -> Option<Value> {
    if !valid_week(week) {
        return None;
    }
    serde_json::from_slice(&std::fs::read(draft_file(app, week)).ok()?).ok()
}

/// Base URL + `?trip=…&day=…` (or `&from=` for the whole week): where the web page opens a day.
fn target(base: &str, d: &Value, whole_week: bool) -> String {
    let enc = |s: &str| crate::util::url_encode(s);
    let trip = d["trip"].as_str().unwrap_or("");
    if whole_week {
        format!("{base}?trip={}&from={}", enc(trip), enc(d["from"].as_str().unwrap_or("")))
    } else {
        format!("{base}?trip={}&day={}", enc(trip), enc(d["day"].as_str().unwrap_or("")))
    }
}

struct Built {
    mail: Mail,
    link_hash: Option<String>,
    unsub_hash: Option<String>,
}

/// One mail. `personal` false = a test mail: its links open the page but sign nobody in.
fn build(app: &App, base: &str, d: &Value, r: &Recipient, personal: bool) -> Built {
    let texts = d["texts"].as_object().cloned().unwrap_or_default();
    let langs: Vec<String> = texts.keys().cloned().collect();
    let t = parse_text(texts.get(&r.lang).and_then(|v| v.as_str()).unwrap_or(""));
    let img = |k: &str| d["images"][k].as_str().map(|n| format!("{base}api/mail/img/{n}"));
    let (map, photo) = (img("map"), img("photo"));
    let (key, unsub) = if personal { (hex::encode(random_bytes(24)), hex::encode(random_bytes(24))) } else { (String::new(), String::new()) };
    let (day_url, week_url, prefs_url) = if personal {
        (format!("{base}mail/open?k={key}"), format!("{base}mail/open?k={key}&to=week"), format!("{base}mail/prefs?u={unsub}"))
    } else {
        (target(base, d, false), target(base, d, true), format!("{base}mail/prefs?u=test"))
    };
    let cfg = app.config();
    let site = cfg["title"].as_str().unwrap_or("fernscout-mini").to_string();
    let credit = d["mapCredit"].as_str().map(String::from);
    let c = Ctx { lang: &r.lang, name: &r.name, site: &site, t: &t, map_url: map.as_deref(), map_credit: credit.as_deref(), photo_url: photo.as_deref(), day_url: &day_url, week_url: &week_url, prefs_url: &prefs_url, others: langs };
    let (subject, html, text) = render(&c);
    let mut headers = vec![];
    if personal {
        headers.push(("List-Unsubscribe".to_string(), format!("<{base}api/mail/unsubscribe?u={unsub}>")));
        headers.push(("List-Unsubscribe-Post".to_string(), "List-Unsubscribe=One-Click".to_string()));
    }
    let subject = if personal { subject } else { format!("[Test {}] {subject}", r.lang) };
    Built {
        mail: Mail { to: r.email.clone(), subject, body: text, html: Some(html), headers },
        link_hash: personal.then(|| sha_hex(key.as_bytes())),
        unsub_hash: personal.then(|| sha_hex(unsub.as_bytes())),
    }
}

/// Sends (or, in log mode, writes `$DATA_DIR/outbox/<week>/<n>-<lang>-<address>.eml`). Blocking.
fn deliver(app: &App, week: &str, n: usize, m: Mail) -> Result<(), String> {
    if !app.mailer.is_log() {
        return app.mailer.send(m);
    }
    let from: lettre::message::Mailbox = app.mail_from.as_deref().unwrap_or(LOG_FROM).parse().map_err(|e| format!("MINI_MAIL_FROM: {e}"))?;
    let msg = crate::mail::message(&from, &m)?;
    let safe: String = m.to.chars().map(|c| if c.is_ascii_alphanumeric() || c == '.' || c == '-' { c } else { '_' }).collect();
    let lang = m.headers.iter().find(|(k, _)| k == "X-Mini-Lang").map(|(_, v)| v.clone()).unwrap_or_default();
    let f = app.data.join("outbox").join(week).join(format!("{n:03}-{lang}-{safe}.eml"));
    atomic_write(&f, &msg.formatted()).map_err(|e| e.to_string())?;
    eprintln!("mail (log mode, not sent) to {}: {} -> {}", m.to, m.subject, f.display());
    Ok(())
}

fn job_set(app: &App, f: impl FnOnce(&mut Job)) {
    if let Some(j) = app.mail_job.lock().unwrap().as_mut() {
        f(j)
    }
}

async fn run_job(app: Arc<App>, base: String, d: Value, list: Vec<Recipient>, test: bool) {
    let week = d["week"].as_str().unwrap_or("").to_string();
    for (i, r) in list.into_iter().enumerate() {
        if app.mail_job.lock().unwrap().as_ref().map(|j| j.cancel).unwrap_or(true) {
            break;
        }
        if i > 0 && app.mail_gap_ms > 0 {
            tokio::time::sleep(std::time::Duration::from_millis(app.mail_gap_ms)).await;
        }
        let mut b = build(&app, &base, &d, &r, !test);
        if app.mailer.is_log() {
            b.mail.headers.push(("X-Mini-Lang".into(), r.lang.clone()));
        }
        if !test {
            let db = app.db.lock().unwrap();
            let ok = db.execute(
                "INSERT INTO mail_sends(week, email, name, lang, status, ts, link_hash, link_expires, link_used, unsub_hash) VALUES (?1,?2,?3,?4,'sending',?5,?6,?7,0,?8)
                 ON CONFLICT(week, email) DO UPDATE SET name = excluded.name, lang = excluded.lang, status = 'sending', error = NULL, ts = excluded.ts,
                   link_hash = excluded.link_hash, link_expires = excluded.link_expires, link_used = 0, unsub_hash = excluded.unsub_hash WHERE status <> 'sent'",
                rusqlite::params![week, r.email, r.name, r.lang, now_secs(), b.link_hash, now_secs() + LINK_DAYS * 86400, b.unsub_hash],
            );
            if !matches!(ok, Ok(1)) {
                // sent meanwhile (a second job), or the database refused: never twice
                job_set(&app, |j| j.failed += ok.is_err() as usize);
                continue;
            }
        }
        let a = app.clone();
        let w2 = week.clone();
        let res = tokio::task::spawn_blocking(move || deliver(&a, &w2, i + 1, b.mail)).await.unwrap_or_else(|e| Err(e.to_string()));
        if !test {
            let (st, e) = match &res { Ok(()) => ("sent", None), Err(e) => ("error", Some(e.clone())) };
            let _ = app.db.lock().unwrap().execute("UPDATE mail_sends SET status = ?1, error = ?2, ts = ?3 WHERE week = ?4 AND email = ?5", rusqlite::params![st, e, now_secs(), week, r.email]);
        }
        match res {
            Ok(()) => job_set(&app, |j| j.done += 1),
            Err(e) => {
                eprintln!("teaser to {} failed: {e}", r.email);
                job_set(&app, |j| j.failed += 1)
            }
        }
    }
    job_set(&app, |j| {
        j.running = false;
        j.finished = Some(now_secs());
    });
}

/// POST api/mail/send (sync token)
/// `{"week", "mail": {trip, day, photo?, from?, to?}, "texts": {"de": "<de.md>", …}, "map": "<base64 PNG>",
///   "only": ["a@example.ch"]?, "langs": {"a@example.ch": "en"}?, "test": false, "to": ["owner@example.ch"]?}`
pub async fn send(State(app): S, headers: HeaderMap, Query(q): Q, Json(b): Json<Value>) -> Res {
    need(&app.sync_token, &headers, &q)?;
    if app.mail_job.lock().unwrap().as_ref().map(|j| j.running).unwrap_or(false) {
        return Err(err(409, "a send is still running; wait for it or POST api/mail/cancel"));
    }
    let test = b["test"] == json!(true);
    let a = app.clone();
    let b2 = b.clone();
    let d = tokio::task::spawn_blocking(move || store_draft(&a, &b2)).await.map_err(|_| err(500, "join"))?.map_err(|(c, m)| err(c, &m))?;
    let week = d["week"].as_str().unwrap_or("").to_string();
    let langs: Vec<String> = d["texts"].as_object().map(|o| o.keys().cloned().collect()).unwrap_or_default();
    let base = link_base(&app, &headers);

    let (list, skipped) = if test {
        let to: Vec<String> = b["to"].as_array().into_iter().flatten().filter_map(|v| norm_email(v)).collect();
        if to.is_empty() || to.len() > MAX_TEST_TO {
            return Err(err(400, "test: \"to\" needs 1 to 5 addresses"));
        }
        // a test mail: every language to every test address
        (to.iter().flat_map(|e| langs.iter().map(move |l| Recipient { email: e.clone(), name: String::new(), lang: l.clone() })).collect::<Vec<_>>(), 0)
    } else {
        let only: Option<Vec<String>> = b["only"].as_array().map(|a| a.iter().filter_map(norm_email).collect());
        let over: BTreeMap<String, String> = b["langs"].as_object().into_iter().flatten().filter_map(|(k, v)| Some((norm_email(&json!(k))?, clean_lang(v)?))).collect();
        let db = app.db.lock().unwrap();
        let all = recipients(&app, &db).map_err(|e| err(500, &e))?;
        let mut sent = std::collections::HashSet::new();
        {
            let mut st = db.prepare("SELECT email FROM mail_sends WHERE week = ?1 AND status = 'sent'").map_err(|e| err(500, &e.to_string()))?;
            for e in st.query_map([&week], |r| r.get::<_, String>(0)).map_err(|e| err(500, &e.to_string()))?.flatten() {
                sent.insert(e);
            }
        }
        let mut list = vec![];
        let mut skipped = 0;
        for (email, name, lang) in all {
            if only.as_ref().map(|o| !o.contains(&email)).unwrap_or(false) {
                continue;
            }
            if sent.contains(&email) {
                skipped += 1;
                continue;
            }
            let want = over.get(&email).cloned().or(lang);
            let Some(l) = pick_lang(want.as_deref(), &langs) else { continue };
            list.push(Recipient { email, name, lang: l });
        }
        (list, skipped)
    };
    let mut by_lang: BTreeMap<String, usize> = BTreeMap::new();
    for r in &list {
        *by_lang.entry(r.lang.clone()).or_default() += 1;
    }
    let job = Job { week: week.clone(), test, total: list.len(), running: !list.is_empty(), started: now_secs(), finished: list.is_empty().then(now_secs), ..Default::default() };
    *app.mail_job.lock().unwrap() = Some(job.clone());
    if !list.is_empty() {
        tokio::spawn(run_job(app.clone(), base, d, list, test));
    }
    Ok(json(json!({"week": week, "test": test, "total": job.total, "alreadySent": skipped, "languages": by_lang, "logMode": app.mailer.is_log(), "secondsPerMail": app.mail_gap_ms as f64 / 1000.0})))
}

/// GET api/mail/status?week=<week> (sync token): the running or last job and the send log of that week.
pub async fn status(State(app): S, headers: HeaderMap, Query(q): Q) -> Res {
    need(&app.sync_token, &headers, &q)?;
    let job = app.mail_job.lock().unwrap().clone();
    let week = q.get("week").cloned().or_else(|| job.as_ref().map(|j| j.week.clone())).unwrap_or_default();
    let db = app.db.lock().unwrap();
    let mut st = db.prepare("SELECT email, name, lang, status, error, ts FROM mail_sends WHERE week = ?1 ORDER BY ts, email").map_err(|e| err(500, &e.to_string()))?;
    let log: Vec<Value> = st
        .query_map([&week], |r| {
            Ok(json!({"email": r.get::<_, String>(0)?, "name": r.get::<_, String>(1)?, "lang": r.get::<_, String>(2)?, "status": r.get::<_, String>(3)?, "error": r.get::<_, Option<String>>(4)?, "t": r.get::<_, i64>(5)?}))
        })
        .map_err(|e| err(500, &e.to_string()))?
        .flatten()
        .collect();
    let job = job.filter(|j| j.week == week).map(|j| j.to_json());
    Ok(json(json!({"week": week, "job": job, "log": log, "logMode": app.mailer.is_log()})))
}

/// POST api/mail/cancel (sync token): stops after the mail being sent now.
pub async fn cancel(State(app): S, headers: HeaderMap, Query(q): Q) -> Res {
    need(&app.sync_token, &headers, &q)?;
    let mut g = app.mail_job.lock().unwrap();
    let running = g.as_ref().map(|j| j.running).unwrap_or(false);
    if let Some(j) = g.as_mut() {
        j.cancel = true;
    }
    Ok(json(json!({"cancelled": running})))
}

/// GET api/mail/img/<name>: a photo or map of a sent draft (public, cannot be guessed).
pub async fn img(State(app): S, Path(name): Path<String>) -> Res {
    let (stem, ext) = name.rsplit_once('.').ok_or_else(|| err(404, "not found"))?;
    if stem.len() != 40 || !stem.chars().all(|c| c.is_ascii_hexdigit()) || !matches!(ext, "jpg" | "png") {
        return Err(err(404, "not found"));
    }
    let b = tokio::fs::read(img_dir(&app).join(&name)).await.map_err(|_| err(404, "not found"))?;
    let ct = if ext == "png" { "image/png" } else { "image/jpeg" };
    Ok(([(header::CONTENT_TYPE, ct), (header::CACHE_CONTROL, "public, max-age=31536000, immutable"), (header::REFERRER_POLICY, "no-referrer")], b).into_response())
}

// ---------- the reader's side ----------

fn html_page(lang: &str, title: &str, body: &str) -> Response {
    let h = format!(
        r#"<!doctype html><html lang="{l}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer"><meta name="robots" content="noindex">
<title>{t}</title><style>body{{margin:0;font:400 17px/1.5 {FONT};background:#f1f3f5;color:#0f1115}}main{{max-width:480px;margin:10vh auto;padding:24px;background:#fff;border-radius:10px}}button{{font:600 16px/1 {FONT};padding:14px 20px;border-radius:8px;border:0;background:#d13b2e;color:#fff;cursor:pointer;margin:6px 6px 0 0;min-height:44px}}button.l{{background:transparent;color:#0f1115;border:1px solid #c9ced6}}.mut{{color:#6b717d;font-size:15px}}@media (prefers-color-scheme:dark){{body{{background:#0f1115;color:#e9ecf1}}main{{background:#161920}}button.l{{color:#e9ecf1;border-color:#353a43}}.mut{{color:#969ca8}}}}</style></head><body><main>{body}</main></body></html>"#,
        l = esc(lang),
        t = esc(title),
    );
    ([(header::CONTENT_TYPE, "text/html; charset=utf-8"), (header::CACHE_CONTROL, "no-store"), (header::REFERRER_POLICY, "no-referrer")], h).into_response()
}

/// GET mail/open?k=<key>[&to=week]: the button in the mail. The page itself only posts the key (mail scanners
/// that open links use nothing up), takes it out of the address and opens the day.
pub async fn open(State(app): S, headers: HeaderMap, Query(q): Q) -> Res {
    let base = link_base(&app, &headers);
    let key = q.get("k").cloned().unwrap_or_default();
    let week: Option<String> = (!key.is_empty() && key.len() <= 200).then(|| {
        let db = app.db.lock().unwrap();
        db.query_row("SELECT week FROM mail_sends WHERE link_hash = ?1", [sha_hex(key.as_bytes())], |r| r.get(0)).ok()
    }).flatten();
    let d = week.and_then(|w| load_draft(&app, &w));
    let to = d.as_ref().map(|d| target(&base, d, q.get("to").map(|s| s == "week").unwrap_or(false))).unwrap_or_else(|| base.clone());
    let js = |s: &str| serde_json::to_string(s).unwrap().replace('<', "\\u003c");
    let body = format!(
        r#"<p class="mut">…</p><noscript><p><a href="{to_h}">{to_h}</a></p></noscript>
<script>(function(){{var B={b},T={t},K={k};history.replaceState(null,'',location.pathname);
function go(x){{location.replace(T+(x||''))}}
fetch(B+'api/me',{{credentials:'same-origin'}}).then(function(r){{return r.json()}}).then(function(me){{
 if(me.signedIn||!K)return go('');
 return fetch(B+'api/auth/mail-key',{{method:'POST',credentials:'same-origin',headers:{{'content-type':'application/json'}},body:JSON.stringify({{key:K}})}}).then(function(r){{go(r.ok?'':'&signin=1')}});
}}).catch(function(){{go('')}});}})();</script>"#,
        to_h = esc(&to),
        b = js(&base),
        t = js(&to),
        k = js(&key),
    );
    Ok(html_page("de", "…", &body))
}

/// POST api/auth/mail-key {key}: the personal key from a teaser. The first use signs the reader in (session
/// as after a code); a key used before, expired, or for someone who may no longer sign in: 401, and the page
/// asks for the mail code instead (a forwarded mail never signs in a second person).
pub async fn mail_key(State(app): S, Json(b): Json<Value>) -> Res {
    let key = b["key"].as_str().unwrap_or("").trim().to_string();
    let bad = || err(401, "this link was used already or has expired; sign in with the code from a mail");
    if key.is_empty() || key.len() > 200 {
        return Err(bad());
    }
    let sid = hex::encode(random_bytes(16));
    let db = app.db.lock().unwrap();
    let row: Option<(i64, String, String)> = db
        .query_row(
            "SELECT id, email, name FROM mail_sends WHERE link_hash = ?1 AND link_used = 0 AND status = 'sent' AND link_expires > ?2",
            rusqlite::params![sha_hex(key.as_bytes()), now_secs()],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .ok();
    let Some((id, email, name)) = row else { return Err(bad()) };
    db.execute("UPDATE mail_sends SET link_used = 1 WHERE id = ?1", [id]).map_err(|e| err(500, &e.to_string()))?;
    if allowed(&app, &db, &email) != Allow::Yes {
        return Err(bad());
    }
    // the reader's own name if they have one, else the one the owner gave them
    let name: String = db.query_row("SELECT name FROM readers WHERE email = ?1", [&email], |r| r.get(0)).ok().filter(|n: &String| !n.is_empty()).unwrap_or(name);
    finish(&app, &db, &email, &name, sid)
}

/// The address an unsubscribe / settings token belongs to.
fn by_unsub(db: &rusqlite::Connection, u: &str) -> Option<(String, String, String)> {
    if u.is_empty() || u.len() > 200 {
        return None;
    }
    db.query_row("SELECT email, name, lang FROM mail_sends WHERE unsub_hash = ?1", [sha_hex(u.as_bytes())], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?))).ok()
}

/// Changes the reader's teaser setting and/or language (a reader the server does not have yet, from
/// guests.json, gets a row). Counts as a change for the contacts sync. Never lets anyone in: a new row is
/// not approved, so whether they may sign in still depends on guests.json alone.
pub fn set_prefs(db: &rusqlite::Connection, email: &str, name: &str, mail: Option<&str>, lang: Option<&str>) -> Result<(), String> {
    let now = now_secs();
    db.execute(
        "INSERT INTO readers(email, name, status, approved, invited_by, created, updated, mail, lang) VALUES (?1, ?2, 'active', 0, 'owner', ?3, ?3, COALESCE(?4, 'weekly'), ?5)
         ON CONFLICT(email) DO UPDATE SET mail = COALESCE(?4, mail), lang = COALESCE(?5, lang), updated = ?3",
        rusqlite::params![email, name, now, mail, lang],
    )
    .map(|_| ())
    .map_err(|e| e.to_string())
}

/// POST api/mail/unsubscribe?u=<token>: RFC 8058 one-click (List-Unsubscribe-Post), and the page's button.
pub async fn unsubscribe(State(app): S, Query(q): Q) -> Res {
    let u = q.get("u").cloned().unwrap_or_default();
    let db = app.db.lock().unwrap();
    let (email, name, _) = by_unsub(&db, &u).ok_or_else(|| err(404, "unknown link"))?;
    set_prefs(&db, &email, &name, Some("off"), None).map_err(|e| err(500, &e))?;
    Ok(json(json!({"mail": "off"})))
}

struct PrefWords {
    title: &'static str,
    on: &'static str,
    off: &'static str,
    stop: &'static str,
    again: &'static str,
    lang: &'static str,
    done: &'static str,
    test: &'static str,
}

fn pref_words(l: &str) -> PrefWords {
    match l {
        "de" => PrefWords { title: "Wochen-Teaser", on: "Du bekommst einmal pro Woche einen kurzen Teaser.", off: "Du bekommst keine Wochen-Teaser mehr. Die Seite kannst du weiter lesen.", stop: "Keine Teaser mehr", again: "Wieder bekommen", lang: "Sprache der Teaser", done: "Gespeichert.", test: "Das war eine Testmail: hier gibt es nichts einzustellen." },
        "hu" => PrefWords { title: "Heti levél", on: "Hetente egyszer kapsz egy rövid levelet.", off: "Nem kapsz több heti levelet. Az oldalt továbbra is olvashatod.", stop: "Nem kérek több levelet", again: "Újra kérem", lang: "A levelek nyelve", done: "Elmentve.", test: "Ez egy tesztlevél volt: itt nincs mit beállítani." },
        _ => PrefWords { title: "Weekly teaser", on: "You get a short teaser once a week.", off: "You get no more weekly teasers. You can still read the site.", stop: "No more teasers", again: "Get them again", lang: "Language of the teasers", done: "Saved.", test: "That was a test mail: there is nothing to set here." },
    }
}

const LANG_NAMES: [(&str, &str); 3] = [("de", "Deutsch"), ("en", "English"), ("hu", "Magyar")];

/// GET mail/prefs?u=<token>[&lang=xx]: the reader's teaser settings (from the footer link).
pub async fn prefs_page(State(app): S, Query(q): Q) -> Res {
    let u = q.get("u").cloned().unwrap_or_default();
    let shown = q.get("lang").and_then(|l| clean_lang(&json!(l)));
    let (email, name, lang) = {
        let db = app.db.lock().unwrap();
        match by_unsub(&db, &u) {
            Some(x) => x,
            None => {
                let l = shown.unwrap_or_else(|| "en".into());
                let w = pref_words(&l);
                return Ok(html_page(&l, w.title, &format!("<h1>{}</h1><p>{}</p>", esc(w.title), esc(w.test))));
            }
        }
    };
    let (mail, cur): (String, Option<String>) = {
        let db = app.db.lock().unwrap();
        db.query_row("SELECT mail, lang FROM readers WHERE email = ?1", [&email], |r| Ok((r.get(0)?, r.get(1)?))).unwrap_or(("weekly".into(), None))
    };
    let l = shown.clone().or(cur).unwrap_or(lang);
    let w = pref_words(&l);
    let js = |s: &str| serde_json::to_string(s).unwrap().replace('<', "\\u003c");
    let langs: String = LANG_NAMES.iter().map(|(c, n)| format!(r#"<button class="l" data-lang="{c}"{}>{n}</button>"#, if *c == l { r#" aria-pressed="true""# } else { "" })).collect();
    let body = format!(
        r#"<h1>{title}</h1><p class="mut">{who}</p><p id="st">{state}</p><p><button id="tg">{btn}</button></p><h2 style="font-size:17px;margin:24px 0 4px">{lang}</h2><p>{langs}</p><p class="mut" id="ok" hidden>{done}</p>
<script>(function(){{var U={u},on={on};history.replaceState(null,'',location.pathname);
function post(b){{b.u=U;return fetch('../api/mail/prefs',{{method:'POST',headers:{{'content-type':'application/json'}},body:JSON.stringify(b)}}).then(function(r){{if(r.ok)document.getElementById('ok').hidden=false;return r.ok}})}}
document.getElementById('tg').onclick=function(){{post({{mail:on?'off':'weekly'}}).then(function(ok){{if(ok)location.replace(location.pathname+'?u='+U)}})}};
document.querySelectorAll('[data-lang]').forEach(function(b){{b.onclick=function(){{post({{lang:b.dataset.lang}}).then(function(ok){{if(ok)location.replace(location.pathname+'?u='+U+'&lang='+b.dataset.lang)}})}}}});}})();</script>"#,
        title = esc(w.title),
        who = esc(&format!("{name} · {email}")),
        state = esc(if mail == "off" { w.off } else { w.on }),
        btn = esc(if mail == "off" { w.again } else { w.stop }),
        lang = esc(w.lang),
        done = esc(w.done),
        u = js(&u),
        on = if mail == "off" { "false" } else { "true" },
    );
    Ok(html_page(&l, w.title, &body))
}

/// POST api/mail/prefs {u, mail?: "weekly"|"off", lang?}: from the settings page.
pub async fn prefs_post(State(app): S, Json(b): Json<Value>) -> Res {
    let u = b["u"].as_str().unwrap_or("").to_string();
    let mail = match b["mail"].as_str() {
        None => None,
        Some(m @ ("weekly" | "off")) => Some(m),
        Some(_) => return Err(err(400, "mail: weekly or off")),
    };
    let lang = match &b["lang"] {
        Value::Null => None,
        v => Some(clean_lang(v).ok_or_else(|| err(400, "lang: a two-letter code"))?),
    };
    let db = app.db.lock().unwrap();
    let (email, name, _) = by_unsub(&db, &u).ok_or_else(|| err(404, "unknown link"))?;
    set_prefs(&db, &email, &name, mail, lang.as_deref()).map_err(|e| err(500, &e))?;
    let (m, l): (String, Option<String>) = db.query_row("SELECT mail, lang FROM readers WHERE email = ?1", [&email], |r| Ok((r.get(0)?, r.get(1)?))).map_err(|e| err(500, &e.to_string()))?;
    Ok(json(json!({"mail": m, "lang": l})))
}

/// POST api/me/prefs {lang?, mail?} (reader session): the language chosen on the site, or teasers on/off.
pub async fn me_prefs(State(app): S, headers: HeaderMap, Query(q): Q, Json(b): Json<Value>) -> Res {
    let r = crate::auth::need_reader(&app, &headers, &q)?;
    let mail = match b["mail"].as_str() {
        None => None,
        Some(m @ ("weekly" | "off")) => Some(m),
        Some(_) => return Err(err(400, "mail: weekly or off")),
    };
    let lang = match &b["lang"] {
        Value::Null => None,
        v => Some(clean_lang(v).ok_or_else(|| err(400, "lang: a two-letter code"))?),
    };
    let db = app.db.lock().unwrap();
    set_prefs(&db, &r.email, &clean_name(&json!(r.name)), mail, lang.as_deref()).map_err(|e| err(500, &e))?;
    Ok((StatusCode::OK, json(json!({"mail": mail, "lang": lang}))).into_response())
}

#[cfg(test)]
mod unit {
    use super::*;

    #[test]
    fn parses_texts() {
        let t = parse_text("subject: Woche 2: Phuket\nheader: Woche 2 · 1.–7. Sept.\nbutton: Bucht\ntranslated: yes\n---\nZwei Sätze.\nNoch einer.");
        assert_eq!(t.subject, "Woche 2: Phuket");
        assert_eq!(t.button, "Bucht");
        assert!(t.translated);
        assert_eq!(t.text, "Zwei Sätze.\nNoch einer.");
        assert_eq!(parse_text("Just text").text, "Just text");
    }

    #[test]
    fn picks_languages() {
        let have = vec!["de".to_string(), "en".to_string()];
        assert_eq!(pick_lang(Some("de"), &have).as_deref(), Some("de"));
        assert_eq!(pick_lang(Some("hu"), &have).as_deref(), Some("en"));
        assert_eq!(pick_lang(None, &["de".to_string()]).as_deref(), Some("de"));
        assert_eq!(pick_lang(Some("fr"), &["hu".to_string()]).as_deref(), Some("hu"));
        assert_eq!(clean_lang(&json!("de-CH")).as_deref(), Some("de"));
        assert_eq!(clean_lang(&json!("deu")), None);
        assert!(valid_week("2025-W36") && !valid_week("2025-36") && !valid_week("../W36"));
    }

    #[test]
    fn renders_escaped_with_every_part() {
        let t = Text { subject: "Week <2>".into(), title: String::new(), header: "Week 2".into(), button: "Bay".into(), caption: "Kayak".into(), stats: "7 days".into(), signature: "Sevi".into(), translated: false, text: "Two & more.".into() };
        let c = Ctx { lang: "en", name: "Lukas", site: "Sevi + Viki", t: &t, map_url: Some("https://x/m.png"), map_credit: Some("© OpenStreetMap"), photo_url: Some("https://x/p.jpg"), day_url: "https://x/mail/open?k=1", week_url: "https://x/mail/open?k=1&to=week", prefs_url: "https://x/mail/prefs?u=2", others: vec!["de".into(), "en".into()] };
        let (s, h, x) = render(&c);
        assert_eq!(s, "Week <2>");
        assert!(h.contains("Week &lt;2&gt;") && !h.contains("Week <2>"));
        assert!(h.contains("Hi Lukas,") && h.contains("Open the day: Bay") && h.contains("Auf Deutsch lesen") && !h.contains("Read in English"));
        assert!(h.contains("prefers-color-scheme:dark") && h.contains("https://x/m.png") && h.contains("mail/prefs?u=2&amp;lang=de"));
        assert!(x.contains("Two & more.") && x.contains("https://x/mail/open?k=1") && x.contains("No more weekly teasers: https://x/mail/prefs?u=2"));
        // no tracking: the only images are the map and the photo
        assert_eq!(h.matches("<img").count(), 2);
    }
}
