//! The pictures chat apps show for a file link (contracts/publish-api.md "Chat preview cards", look C).
//! The server draws them itself from what it already knows without the key: the workspace's name and look, and the
//! kind of file when the sender shared a preview. It never decodes a picture somebody sent.
use crate::db::Workspace;
use crate::{util, State};
use resvg::{tiny_skia, usvg};
use serde_json::Value;
use std::collections::HashMap;
use std::sync::{Arc, Mutex, OnceLock};

pub const W: u32 = 1200;
pub const H: u32 = 630;
const BOLD: &[u8] = include_bytes!("../assets/Inter-Bold.subset.ttf");
const MEDIUM: &[u8] = include_bytes!("../assets/Inter-Medium.subset.ttf");

const LOCK: &str = r#"<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>"#;
const CLOCK: &str = r#"<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>"#;

/// A kind of file the sender's computer may name: (id, words of the title, word on the card, drawing).
pub struct Kind {
    pub id: &'static str,
    pub title: &'static str,
    label: &'static str,
    drawing: &'static str,
}

const PAGE: &str = r#"<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"/><path d="M14 2v5a1 1 0 0 0 1 1h5"/>"#;

pub const KINDS: &[Kind] = &[
    Kind {
        id: "photo",
        title: "A photo",
        label: "Photo",
        drawing: r#"<rect width="18" height="18" x="3" y="3" rx="2" ry="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>"#,
    },
    Kind {
        id: "picture",
        title: "A picture",
        label: "Picture",
        drawing: r#"<rect width="18" height="18" x="3" y="3" rx="2" ry="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>"#,
    },
    Kind {
        id: "pdf",
        title: "A PDF",
        label: "PDF",
        drawing: r#"<path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>"#,
    },
    Kind {
        id: "document",
        title: "A document",
        label: "Document",
        drawing: r#"<path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>"#,
    },
    Kind {
        id: "spreadsheet",
        title: "A spreadsheet",
        label: "Spreadsheet",
        drawing: r#"<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M3 9h18M3 15h18M9 9v12M15 9v12"/>"#,
    },
    Kind {
        id: "presentation",
        title: "A presentation",
        label: "Presentation",
        drawing: r#"<path d="M2 3h20"/><path d="M21 3v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V3"/><path d="m7 21 5-5 5 5"/>"#,
    },
    Kind {
        id: "page",
        title: "A web page",
        label: "Web page",
        drawing: r#"<rect width="20" height="16" x="2" y="4" rx="2"/><path d="M10 4v4M2 8h20M6 4v4"/>"#,
    },
    Kind {
        id: "video",
        title: "A video",
        label: "Video",
        drawing: r#"<circle cx="12" cy="12" r="10"/><path d="m10 8 6 4-6 4z"/>"#,
    },
    Kind {
        id: "audio",
        title: "An audio file",
        label: "Audio",
        drawing: r#"<path d="M2 10v3M6 6v11M10 3v18M14 8v7M18 5v13M22 10v3"/>"#,
    },
    Kind {
        id: "archive",
        title: "A ZIP file",
        label: "ZIP file",
        drawing: r#"<rect width="20" height="5" x="2" y="3" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8M10 12h4"/>"#,
    },
];

pub fn kind(id: &str) -> Option<&'static Kind> {
    KINDS.iter().find(|k| k.id == id)
}

/// The workspace as a card may show it; `None` while its "show on shared pages" switch is off.
pub struct Who {
    /// one plain line, at most 60 characters
    pub name: String,
    letter: char,
    dark: String,
    light: String,
    icon: Option<String>,
}

fn look_data() -> &'static Value {
    static D: OnceLock<Value> = OnceLock::new();
    D.get_or_init(|| {
        serde_json::from_str(include_str!("../../contracts/look.json")).expect("look.json")
    })
}

/// The icon drawings of the web pages (generated from contracts/look/icons), as SVG elements.
fn drawing(id: &str) -> Option<String> {
    static D: OnceLock<Value> = OnceLock::new();
    let v = D.get_or_init(|| {
        let js = include_str!("../web/look-data.js");
        let start = js.find("= {").expect("look-data.js") + 2;
        serde_json::from_str(js[start..].trim().trim_end_matches(';')).expect("look-data.js")
    });
    let mut out = String::new();
    for el in v["drawings"].get(id)?.as_array()? {
        out.push_str(&format!("<{}", el[0].as_str()?));
        for (k, val) in el[1].as_object()? {
            out.push_str(&format!(" {k}=\"{}\"", util::esc(val.as_str()?)));
        }
        out.push_str("/>");
    }
    Some(out)
}

/// `clean(name)` of contracts/look.md.
fn clean(name: &str) -> String {
    use unicode_normalization::UnicodeNormalization;
    name.nfc().collect::<String>().trim().to_string()
}

/// The Automatic colour (contracts/look.md "Default"): colours[djb2_32(clean(name)) % 12].
pub fn default_color(name: &str) -> &'static str {
    let h = clean(name)
        .bytes()
        .fold(5381u32, |h, b| h.wrapping_mul(33).wrapping_add(b as u32));
    let colors = look_data()["colors"].as_array().unwrap();
    colors[h as usize % colors.len()]["id"].as_str().unwrap()
}

/// The letter of a workspace with no icon (contracts/look.md "Default").
pub fn letter(name: &str) -> char {
    use unicode_general_category::{get_general_category as cat, GeneralCategory as G};
    let Some(c) = clean(name).chars().find(|c| {
        matches!(
            cat(*c),
            G::UppercaseLetter
                | G::LowercaseLetter
                | G::TitlecaseLetter
                | G::ModifierLetter
                | G::OtherLetter
                | G::DecimalNumber
                | G::LetterNumber
                | G::OtherNumber
        )
    }) else {
        return '?';
    };
    let mut up = c.to_uppercase();
    match (up.next(), up.next()) {
        (Some(u), None) => u,
        _ => c,
    }
}

impl Who {
    pub fn of(w: &Workspace) -> Option<Who> {
        if !w.show_on_shared_pages {
            return None;
        }
        let name = util::plain_line(&w.name, 60);
        if name.is_empty() {
            return None;
        }
        let find = |id: &str| {
            look_data()["colors"]
                .as_array()
                .unwrap()
                .iter()
                .find(|c| c["id"] == id)
        };
        let c = w
            .color
            .as_deref()
            .and_then(find)
            .or_else(|| find(default_color(&w.name)))?;
        Some(Who {
            letter: letter(&w.name),
            dark: c["dark"].as_str()?.into(),
            light: c["light"].as_str()?.into(),
            icon: w.icon.as_deref().and_then(drawing),
            name,
        })
    }
}

fn face(bold: bool) -> &'static ttf_parser::Face<'static> {
    static B: OnceLock<ttf_parser::Face<'static>> = OnceLock::new();
    static M: OnceLock<ttf_parser::Face<'static>> = OnceLock::new();
    if bold {
        B.get_or_init(|| ttf_parser::Face::parse(BOLD, 0).expect("font"))
    } else {
        M.get_or_init(|| ttf_parser::Face::parse(MEDIUM, 0).expect("font"))
    }
}

fn width(s: &str, size: f32, bold: bool) -> f32 {
    let f = face(bold);
    let units: u32 = s
        .chars()
        .map(|c| {
            f.glyph_index(c)
                .and_then(|g| f.glyph_hor_advance(g))
                .unwrap_or(0) as u32
        })
        .sum();
    units as f32 * size / f.units_per_em() as f32
}

/// The part of a name the card's font can draw, cut with "…" to `max` pixels. Empty when nothing readable is left
/// (the chip then shows the icon alone; the title in the chat still has the whole name).
fn fit(name: &str, size: f32, max: f32) -> String {
    let f = face(true);
    let known: String = name
        .chars()
        .filter(|c| f.glyph_index(*c).is_some())
        .collect();
    let known = known.split_whitespace().collect::<Vec<_>>().join(" ");
    if !known.chars().any(char::is_alphanumeric) {
        return String::new();
    }
    if width(&known, size, true) <= max {
        return known;
    }
    let mut cut: Vec<char> = known.chars().collect();
    while !cut.is_empty() {
        cut.pop();
        let s = format!("{}…", cut.iter().collect::<String>().trim_end());
        if width(&s, size, true) <= max {
            return s;
        }
    }
    String::new()
}

fn text(x: f32, y: f32, size: f32, bold: bool, fill: &str, anchor: &str, s: &str) -> String {
    let weight = if bold { 700 } else { 500 };
    format!(
        "<text x=\"{x}\" y=\"{y}\" font-family=\"Inter\" font-size=\"{size}\" font-weight=\"{weight}\" fill=\"{fill}\" text-anchor=\"{anchor}\">{}</text>",
        util::esc(s)
    )
}

fn lines(x: f32, y: f32, scale: f32, stroke: &str, drawing: &str) -> String {
    format!(
        "<g transform=\"translate({x} {y}) scale({scale})\" fill=\"none\" stroke=\"{stroke}\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\">{drawing}</g>"
    )
}

/// The workspace chip on the top edge (or the plain "orch" one). Chip, mark and ribbon stay inside the middle
/// 630 pixels: some chat apps cut a small square out of the picture.
fn chip(who: Option<&Who>) -> String {
    let pill = |x: f32, w: f32| {
        format!("<rect x=\"{x}\" y=\"10\" width=\"{w}\" height=\"68\" rx=\"34\" fill=\"#ffffff\" stroke=\"#d3d9e0\" stroke-width=\"2\"/>")
    };
    let Some(w) = who else {
        return pill(530.0, 140.0) + &text(600.0, 56.0, 34.0, true, "#0b6b56", "middle", "orch");
    };
    let name = fit(&w.name, 34.0, 440.0);
    let wide = if name.is_empty() {
        68.0
    } else {
        68.0 + 8.0 + width(&name, 34.0, true) + 30.0
    };
    let x = 600.0 - wide / 2.0;
    let mut s = pill(x, wide);
    s += &format!(
        "<circle cx=\"{}\" cy=\"44\" r=\"25\" fill=\"{}\"/>",
        x + 34.0,
        w.dark
    );
    s += &match &w.icon {
        Some(d) => lines(x + 34.0 - 14.4, 44.0 - 14.4, 1.2, "#15181d", d),
        None => {
            let l = if face(true).glyph_index(w.letter).is_some() {
                w.letter
            } else {
                '•'
            };
            text(
                x + 34.0,
                54.5,
                30.0,
                true,
                "#15181d",
                "middle",
                &l.to_string(),
            )
        }
    };
    s + &text(x + 76.0, 56.0, 34.0, true, "#15181d", "start", &name)
}

fn ribbon(words: &str) -> String {
    let size = 32.0;
    let wide = 30.0 + 32.0 + 12.0 + width(words, size, true) + 32.0;
    let x = 600.0 - wide / 2.0;
    format!("<rect x=\"{x}\" y=\"548\" width=\"{wide}\" height=\"70\" rx=\"35\" fill=\"#15181d\"/>")
        + &lines(x + 30.0, 567.0, 1.333, "#61d5b8", LOCK)
        + &text(x + 74.0, 594.5, size, true, "#edf0f3", "start", words)
}

const FRAME: &str = r##"<rect x="40" y="44" width="1120" height="542" rx="34" fill="none" stroke="#ffffff" stroke-width="6"/>"##;
const GLASS: &str = r##"<rect width="1200" height="630" fill="#edf0f3"/><rect x="40" y="44" width="1120" height="542" rx="34" fill="#dfe4ea"/>"##;

fn svg(body: &str) -> String {
    format!("<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"{W}\" height=\"{H}\" viewBox=\"0 0 {W} {H}\">{body}</svg>")
}

fn mark(drawing: &str, title: &str, sub: &str) -> String {
    "<circle cx=\"600\" cy=\"226\" r=\"92\" fill=\"#ffffff\" fill-opacity=\".94\"/>".to_string()
        + &lines(562.0, 188.0, 3.167, "#15181d", drawing)
        + &text(600.0, 408.0, 64.0, true, "#15181d", "middle", title)
        + &text(600.0, 468.0, 38.0, false, "#3a424d", "middle", sub)
}

/// Nothing about the file: frosted glass in the workspace colour with a lock.
pub fn private(who: Option<&Who>) -> String {
    let (one, two) = who.map_or(("#61d5b8", "#0b6b56"), |w| (&w.dark, &w.light));
    let glow = |id: &str, color: &str, alpha: &str| {
        format!("<radialGradient id=\"{id}\"><stop offset=\"0\" stop-color=\"{color}\" stop-opacity=\"{alpha}\"/><stop offset=\".45\" stop-color=\"{color}\" stop-opacity=\"{alpha}\"/><stop offset=\"1\" stop-color=\"{color}\" stop-opacity=\"0\"/></radialGradient>")
    };
    let body = format!(
        "<defs>{}{}{}<clipPath id=\"in\"><rect x=\"40\" y=\"44\" width=\"1120\" height=\"542\" rx=\"34\"/></clipPath></defs>{GLASS}<g clip-path=\"url(#in)\"><circle cx=\"600\" cy=\"100\" r=\"260\" fill=\"url(#c)\"/><circle cx=\"230\" cy=\"200\" r=\"330\" fill=\"url(#a)\"/><circle cx=\"330\" cy=\"520\" r=\"300\" fill=\"url(#a)\"/><circle cx=\"960\" cy=\"430\" r=\"360\" fill=\"url(#b)\"/><rect x=\"40\" y=\"44\" width=\"1120\" height=\"542\" fill=\"#ffffff\" fill-opacity=\".34\"/></g>{FRAME}",
        glow("a", one, ".75"),
        glow("b", two, ".6"),
        glow("c", "#8fbef5", ".6"),
    );
    svg(&(body
        + &mark(LOCK, "A private file", "Open the link to see it")
        + &chip(who)
        + &ribbon("Encrypted")))
}

/// The sender shared a preview but no picture: the kind of file as a big mark.
pub fn typed(who: Option<&Who>, k: &Kind) -> String {
    let deep = who.map_or("#0b6b56", |w| &w.light);
    let page = matches!(k.id, "pdf" | "document");
    let drawing = if page {
        format!("{PAGE}{}", k.drawing)
    } else {
        k.drawing.to_string()
    };
    let body = "<rect width=\"1200\" height=\"630\" fill=\"#edf0f3\"/><rect x=\"40\" y=\"44\" width=\"1120\" height=\"542\" rx=\"34\" fill=\"#cfd6de\"/>".to_string()
        + &lines(492.0, 134.0, 9.0, deep, &drawing)
        + &text(600.0, 448.0, 68.0, true, "#15181d", "middle", k.label)
        + FRAME;
    svg(&(body + &chip(who) + &ribbon("Preview · the file stays encrypted")))
}

/// The fixed card of a link that ended (or never was one): the same for everyone, names nobody.
pub fn ended() -> String {
    svg(&(GLASS.to_string()
        + "<rect x=\"40\" y=\"44\" width=\"1120\" height=\"542\" rx=\"34\" fill=\"none\" stroke=\"#79838f\" stroke-width=\"3\" stroke-dasharray=\"14 12\"/>"
        + &mark(CLOCK, "This link has ended", "Ask the sender for a new link")))
}

/// What the sender's computer lays over its own picture: everything but the inside of the frame, which is
/// see-through (1120 x 542 at 40, 44).
pub fn overlay(who: Option<&Who>, mosaic: bool) -> String {
    let words = if mosaic {
        "Rough preview · the file stays encrypted"
    } else {
        "Preview · the file stays encrypted"
    };
    let mat = "<path fill=\"#edf0f3\" fill-rule=\"evenodd\" d=\"M0 0H1200V630H0Z M74 44H1126A34 34 0 0 1 1160 78V552A34 34 0 0 1 1126 586H74A34 34 0 0 1 40 552V78A34 34 0 0 1 74 44Z\"/>";
    svg(&(mat.to_string() + FRAME + &chip(who) + &ribbon(words)))
}

/// A short name for the drawing, for `?v=`: a changed look is a new address, so no chat app keeps the old one.
pub fn version(svg: &str) -> String {
    util::sha256_hex(svg)[..12].to_string()
}

fn draw(svg: &str) -> Result<Vec<u8>, String> {
    static FONTS: OnceLock<Arc<usvg::fontdb::Database>> = OnceLock::new();
    let fontdb = FONTS
        .get_or_init(|| {
            let mut db = usvg::fontdb::Database::new();
            db.load_font_data(BOLD.to_vec());
            db.load_font_data(MEDIUM.to_vec());
            Arc::new(db)
        })
        .clone();
    let opt = usvg::Options {
        font_family: "Inter".into(),
        fontdb,
        ..Default::default()
    };
    let tree = usvg::Tree::from_str(svg, &opt).map_err(|e| e.to_string())?;
    let mut map = tiny_skia::Pixmap::new(W, H).ok_or("no pixmap")?;
    resvg::render(&tree, tiny_skia::Transform::default(), &mut map.as_mut());
    encode(&map).map_err(|e| e.to_string())
}

/// PNG with row filters, and without the alpha channel when nothing is see-through: the soft colours of the private
/// card stay well under the 300 KB some chat apps take.
fn encode(map: &tiny_skia::Pixmap) -> Result<Vec<u8>, png::EncodingError> {
    let solid = map.pixels().iter().all(|p| p.alpha() == 255);
    let mut raw = Vec::with_capacity((W * H * 4) as usize);
    for p in map.pixels() {
        let p = p.demultiply();
        raw.extend([p.red(), p.green(), p.blue()]);
        if !solid {
            raw.push(p.alpha());
        }
    }
    let mut out = Vec::new();
    let mut e = png::Encoder::new(&mut out, W, H);
    e.set_color(if solid {
        png::ColorType::Rgb
    } else {
        png::ColorType::Rgba
    });
    e.set_compression(png::Compression::Default);
    e.set_filter(png::FilterType::Paeth);
    e.set_adaptive_filter(png::AdaptiveFilterType::Adaptive);
    e.write_header()?.write_image_data(&raw)?;
    Ok(out)
}

/// Drawn pictures, kept in memory: one per look and kind, so visitors never make the server draw twice.
pub struct Cards {
    done: Mutex<HashMap<String, Arc<Vec<u8>>>>,
    /// at most 2 are drawn at the same time
    turns: tokio::sync::Semaphore,
}

/// About 150 KB each.
const KEEP: usize = 128;

impl Default for Cards {
    fn default() -> Self {
        Cards {
            done: Default::default(),
            turns: tokio::sync::Semaphore::new(2),
        }
    }
}

/// The PNG of a card.
pub async fn png(st: &State, svg: String) -> crate::err::ApiResult<Arc<Vec<u8>>> {
    use crate::err::ApiError;
    let have = |k: &str| st.cards.done.lock().unwrap().get(k).cloned();
    if let Some(p) = have(&svg) {
        return Ok(p);
    }
    let _turn = st.cards.turns.acquire().await.map_err(ApiError::internal)?;
    if let Some(p) = have(&svg) {
        return Ok(p); // drawn while this request waited
    }
    let (svg, made) = tokio::task::spawn_blocking(move || {
        let r = draw(&svg);
        (svg, r)
    })
    .await
    .map_err(ApiError::internal)?;
    let p = Arc::new(made.map_err(ApiError::internal)?);
    let mut done = st.cards.done.lock().unwrap();
    if done.len() >= KEEP {
        done.clear();
    }
    done.insert(svg, p.clone());
    Ok(p)
}
