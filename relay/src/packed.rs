//! Compressed list answers for the phone and the web app (ORCH-5789, relay-api.md "Compressed answers").
//!
//! Compression can give a secret away by the size of an answer: text of someone else that repeats a part of it makes the
//! answer shorter (the BREACH attack). A list answer holds items of several senders, so:
//! - every item is compressed alone, with nothing remembered from the items before it: what one sender wrote never
//!   changes the size of another sender's item;
//! - an item with a link key, a view token, any link with a query, fragment or user part, or a kept key goes as it is,
//!   not compressed at all: its size says what it said before, its length.
//!
//! The answer is one ordinary gzip stream. Every other answer (sign-in, settings, files, streams) stays uncompressed.
use axum::http::{header, HeaderMap, HeaderValue};
use axum::response::{IntoResponse, Response};
use flate2::{Compress, Compression, Crc, FlushCompress};
use serde_json::Value;

/// Smaller answers go as they are: there is nothing to win.
const MIN: usize = 1024;

pub struct Packed {
    gzip: bool,
    body: Value,
}

/// A list answer (`{"items": [...], ...}`), compressed when the client asked for it.
pub fn packed(h: &HeaderMap, body: Value) -> Packed {
    Packed {
        gzip: takes_gzip(h),
        body,
    }
}

impl IntoResponse for Packed {
    fn into_response(self) -> Response {
        let parts = parts(&self.body);
        let size: usize = parts.iter().map(|p| p.bytes.len()).sum();
        let gzip = self.gzip && size >= MIN;
        let bytes = if gzip {
            pack(&parts)
        } else {
            parts.into_iter().flat_map(|p| p.bytes).collect()
        };
        let mut r = bytes.into_response();
        let h = r.headers_mut();
        h.insert(
            header::CONTENT_TYPE,
            HeaderValue::from_static("application/json"),
        );
        h.insert(header::VARY, HeaderValue::from_static("accept-encoding"));
        if gzip {
            h.insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
        }
        r
    }
}

/// Does `Accept-Encoding` name gzip (or `*`), not with `q=0`?
fn takes_gzip(h: &HeaderMap) -> bool {
    h.get_all(header::ACCEPT_ENCODING)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(','))
        .any(|x| {
            let mut p = x.split(';').map(str::trim);
            let name = p.next().unwrap_or("");
            let off = p
                .filter_map(|q| {
                    q.to_ascii_lowercase()
                        .strip_prefix("q=")
                        .map(str::to_string)
                })
                .any(|q| q.trim().parse::<f32>().map_or(true, |n| n <= 0.0));
            (name.eq_ignore_ascii_case("gzip") || name == "*") && !off
        })
}

struct Part<'a> {
    bytes: Vec<u8>,
    /// The item these bytes are; none for the text between the items, which is sent as it is.
    item: Option<&'a Value>,
}

/// The answer's JSON cut into its items and the text between them.
fn parts(body: &Value) -> Vec<Part<'_>> {
    let glue = |s: String| Part {
        bytes: s.into_bytes(),
        item: None,
    };
    let Some(o) = body.as_object() else {
        return vec![glue(body.to_string())];
    };
    let mut out = vec![glue("{".into())];
    for (i, (k, v)) in o.iter().enumerate() {
        let comma = if i > 0 { "," } else { "" };
        let name = Value::from(k.as_str());
        match v.as_array().filter(|_| k == "items") {
            Some(items) => {
                out.push(glue(format!("{comma}{name}:[")));
                for (n, item) in items.iter().enumerate() {
                    let comma = if n > 0 { "," } else { "" };
                    out.push(Part {
                        bytes: format!("{comma}{item}").into_bytes(),
                        item: Some(item),
                    });
                }
                out.push(glue("]".into()));
            }
            None => out.push(glue(format!("{comma}{name}:{v}"))),
        }
    }
    out.push(glue("}".into()));
    out
}

/// Any text or name in the item that may hold a secret, also in the copy of the message its envelope carries.
fn holds_secret(v: &Value) -> bool {
    match v {
        Value::String(s) => crate::phone::text_holds_link_secret(s),
        Value::Array(a) => a.iter().any(holds_secret),
        Value::Object(o) => o.iter().any(|(k, v)| {
            if k == "envelope"
                && v.is_object()
                && copy_holds_secret(crate::phone::envelope_bytes(v))
            {
                return true;
            }
            k == "keep_key" || crate::phone::text_holds_link_secret(k) || holds_secret(v)
        }),
        _ => false,
    }
}

/// The same check on an envelope's copy; one that cannot be read counts as a secret.
fn copy_holds_secret(raw: Option<Vec<u8>>) -> bool {
    raw.and_then(|raw| serde_json::from_slice::<Value>(&raw).ok())
        .is_none_or(|m| holds_secret(&m))
}

/// One gzip stream (RFC 1952) of the parts, each closed on a byte boundary with nothing carried into the next.
fn pack(parts: &[Part]) -> Vec<u8> {
    let mut out = vec![0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 0, 0xff];
    let mut crc = Crc::new();
    let mut z = Compress::new(Compression::default(), false);
    for p in parts {
        crc.update(&p.bytes);
        let open = p.item.is_some_and(|i| !holds_secret(i));
        match open.then(|| squeeze(&mut z, &p.bytes)).flatten() {
            Some(small) if small.len() < p.bytes.len() => out.extend(small),
            _ => store(&mut out, &p.bytes),
        }
    }
    out.extend([1, 0, 0, 0xff, 0xff]); // the last block, empty
    out.extend(crc.sum().to_le_bytes());
    out.extend(crc.amount().to_le_bytes());
    out
}

/// How the compressor ends a full flush: the length of an empty stored block.
const FLUSHED: [u8; 4] = [0, 0, 0xff, 0xff];

/// `b` compressed alone (`z` starts empty) up to a byte boundary; None when the compressor gives up.
fn squeeze(z: &mut Compress, b: &[u8]) -> Option<Vec<u8>> {
    z.reset();
    let mut out = Vec::with_capacity(b.len() / 2 + 64);
    // A call that filled `out` leaves bytes waiting in the compressor. The next call may only hand those out and stop,
    // with room left and the end of `b` not yet written: only a call with nothing waiting before it does the flush.
    let mut waiting = false;
    loop {
        let read = z.total_in() as usize;
        z.compress_vec(&b[read..], &mut out, FlushCompress::Full)
            .ok()?;
        let full = out.len() == out.capacity();
        if !full && !waiting && z.total_in() as usize == b.len() {
            return out.ends_with(&FLUSHED).then_some(out);
        }
        if full {
            out.reserve(out.capacity().max(64));
        }
        waiting = full;
    }
}

/// `b` in stored blocks (RFC 1951 3.2.4): the bytes as they are.
fn store(out: &mut Vec<u8>, b: &[u8]) {
    for c in b.chunks(0xffff) {
        let n = c.len() as u16;
        out.push(0);
        out.extend(n.to_le_bytes());
        out.extend((!n).to_le_bytes());
        out.extend(c);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::io::Read;

    fn open(b: &[u8]) -> Value {
        let mut s = String::new();
        flate2::read::GzDecoder::new(b)
            .read_to_string(&mut s)
            .unwrap();
        serde_json::from_str(&s).unwrap()
    }
    fn size(items: &[Value]) -> usize {
        pack(&parts(&json!({"items": items, "next": null}))).len()
    }
    fn item(text: &str) -> Value {
        json!({"message": {"id": "m_1", "body": {"text": text}}, "workspace_name": "Pilatus"})
    }

    #[test]
    fn the_answer_reads_back_whole() {
        let long = "What was done and what is next, für Zoë. ".repeat(4000); // over two stored blocks
        for body in [
            json!({"items": [], "next": null}),
            json!({"items": [item(&long), item(&format!("{long} https://x.example/f#k=abc")), item("")], "more": true, "next": "c9"}),
            json!([1, 2]),
        ] {
            assert_eq!(open(&pack(&parts(&body))), body);
        }
        assert!(size(&[item(&long)]) < long.len() / 20);
    }

    /// Letters, digits and marks without a pattern, the same on every run.
    fn random_text(n: usize) -> String {
        let mut x = 0x2545_f491_4f6c_dd1d_u64;
        (0..n)
            .map(|_| {
                x ^= x << 13;
                x ^= x >> 7;
                x ^= x << 17;
                (b'0' + (x >> 33) as u8 % 75) as char
            })
            .filter(|c| *c != '\\')
            .collect()
    }

    /// The compressor closes a block about every 31 KB; an item that ends just behind one lost its end.
    #[test]
    fn an_item_that_ends_just_behind_a_block_reads_back_whole() {
        let text = random_text(66_000);
        let (mut broken, plain) = (vec![], Value::Null);
        for n in (31_300..32_400).chain(62_900..64_300).step_by(7) {
            let b = &text.as_bytes()[..n];
            let part = |bytes: &[u8]| Part {
                bytes: bytes.to_vec(),
                item: Some(&plain),
            };
            let zip = pack(&[part(b), part(b"the next item")]);
            let mut back = vec![];
            let read = flate2::read::GzDecoder::new(&zip[..]).read_to_end(&mut back);
            if read.is_err() || back != [b, b"the next item"].concat() {
                broken.push(n);
            }
        }
        assert!(broken.is_empty(), "{broken:?}");
    }

    /// One message full of links: every link once made the check copy the whole rest of the text (256 KB took 1.4 s in
    /// a release build and far longer in a test build; now a few hundredths of a second here).
    #[test]
    fn a_text_full_of_links_is_checked_in_one_pass() {
        let many = item(&"http://a ".repeat(256 * 1024 / 9));
        let last = item(&("http://a ".repeat(256 * 1024 / 9) + "HTTPS://a/?k=1"));
        let t = std::time::Instant::now();
        assert!(!holds_secret(&many));
        assert!(holds_secret(&last));
        let took = t.elapsed();
        assert!(took.as_secs() < 5, "{took:?}");
    }

    /// The attack itself: a sender repeats guesses of a secret next to it, in every place it can write to.
    #[test]
    fn a_guess_of_someone_elses_text_never_changes_the_size() {
        let secret = "The code of the front door is 7351-GROTTO-88.";
        let (right, wrong) = (
            "door is 7351-GROTTO-88.".repeat(40),
            "door is 9264-PLANTS-31.".repeat(40),
        );
        let other = "A line about something else.";
        // after the guess and before it: the secret item costs the same whatever the other sender wrote
        let after = |t: &str| size(&[item(t), item(secret)]) - size(&[item(t), item(other)]);
        let before = |t: &str| size(&[item(secret), item(t)]) - size(&[item(other), item(t)]);
        assert_eq!(after(&right), after(&wrong));
        assert_eq!(before(&right), before(&wrong));
        // a plain compressor over the same answer does tell them apart: the test can see the leak
        let naive = |t: &str| {
            let mut e = flate2::write::GzEncoder::new(vec![], Compression::default());
            std::io::Write::write_all(
                &mut e,
                json!([item(secret), item(t)]).to_string().as_bytes(),
            )
            .unwrap();
            e.finish().unwrap().len()
        };
        assert!(naive(&right) < naive(&wrong));
    }

    #[test]
    fn an_item_with_a_link_secret_is_not_compressed_even_with_the_guess_inside_it() {
        for secret in [
            "https://pub.example/f/f_ab#k=Kk93jfLq02",
            "apv_9f8e7d6c5b4a",
            "https://app.example/?token=Zx81Lm",
            "%61pv_9f8e7d6c5b4a",
            "https://me:pw77aa@host.example/",
        ] {
            let with = |guess: &str| item(&format!("{secret} {}", guess.repeat(30)));
            let half = &secret[secret.len() - 8..];
            assert_eq!(size(&[with(half)]), size(&[with("qwertzui")]), "{secret}");
        }
        let kept = |g: &str| json!({"message": {"body": {"text": g.repeat(30)}, "ext": {"keep_key": {"value": "hunter2hunter2"}}}});
        assert_eq!(size(&[kept("hunter2h")]), size(&[kept("qwertzui")]));
    }

    #[test]
    fn a_secret_only_in_the_envelopes_copy_counts_too() {
        let copy = |s: &str| copy_holds_secret(Some(s.as_bytes().to_vec()));
        assert!(copy(r#"{"text":"https://x.example/f#k=abc"}"#));
        assert!(copy(r#"{"ext":{"keep_key":{"value":"hunter2"}}}"#));
        assert!(copy("not JSON") && copy_holds_secret(None));
        assert!(!copy(r#"{"text":"https://github.com/a/b/pull/7"}"#));
        // a real envelope of the contract (plain text), then one whose copy is missing
        let vectors: Value =
            serde_json::from_str(include_str!("../../contracts/vectors/msgsig-v1.json")).unwrap();
        let real = &vectors["messages"][0];
        assert_eq!(real["name"], "good_text");
        assert!(!holds_secret(
            &json!({"message": {"envelope": real["envelope"]}})
        ));
        assert!(holds_secret(
            &json!({"message": {"envelope": {"sig_v": 1}}})
        ));
    }

    #[test]
    fn only_a_client_that_takes_gzip_gets_it() {
        let takes = |v: &str| {
            let mut h = HeaderMap::new();
            h.insert(header::ACCEPT_ENCODING, v.parse().unwrap());
            takes_gzip(&h)
        };
        assert!(takes("gzip, deflate, br") && takes("br;q=1.0, GZIP;q=0.5") && takes("*"));
        assert!(!takes("br") && !takes("gzip;q=0") && !takes("identity") && !takes("gzip; q=0.0"));
        assert!(!takes_gzip(&HeaderMap::new()));
    }
}
