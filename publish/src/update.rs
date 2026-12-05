//! What the admin page says about versions: the one that runs, and a newer one when the server's own look
//! found it. This process never downloads or replaces a program. The look and the update are the root command
//! `orch-server-update` (`publish/deploy`); its once-a-day look leaves a small note file, which is all that is read here.

use serde_json::{json, Value};
use std::io::Read;
use std::path::Path;

/// Written by `orch-server-update publish --check` (root); the folder belongs to root.
pub const NOTE_FILE: &str = "/var/lib/orch-update/publish.json";
/// The line the admin runs on the server.
pub const COMMAND: &str = "sudo /opt/orch/bin/orch-server-update publish";

/// `1.2.3` as numbers; anything else is no version.
pub fn parse_version(s: &str) -> Option<(u32, u32, u32)> {
    let mut it = s.split('.');
    let mut next = || {
        let p = it.next()?;
        (!p.is_empty() && p.len() <= 5 && p.bytes().all(|c| c.is_ascii_digit()))
            .then(|| p.parse().ok())?
    };
    let v = (next()?, next()?, next()?);
    it.next().is_none().then_some(v)
}

/// The note's `latest` and `checked_at`, when the file is there and as expected.
fn read_note(note: &Path) -> Option<(String, Option<i64>)> {
    let mut text = String::new();
    std::fs::File::open(note)
        .ok()?
        .take(4096)
        .read_to_string(&mut text)
        .ok()?;
    let v: Value = serde_json::from_str(&text).ok()?;
    let latest = v["latest"].as_str()?;
    parse_version(latest)?;
    Some((latest.to_string(), v["checked_at"].as_i64()))
}

/// The answer of `GET /admin/api/version`.
pub fn info(note: &Path, version: &str, commit: &str) -> Value {
    let (latest, checked_at) = match read_note(note) {
        Some((l, t)) => (Some(l), t),
        None => (None, None),
    };
    let newer = match (
        latest.as_deref().and_then(parse_version),
        parse_version(version),
    ) {
        (Some(l), Some(v)) => l > v,
        _ => false,
    };
    json!({"version": version, "commit": commit, "latest": latest, "newer": newer,
           "checked_at": checked_at, "command": COMMAND})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn versions_are_three_numbers() {
        assert_eq!(parse_version("0.2.0"), Some((0, 2, 0)));
        assert_eq!(parse_version("12.0.345"), Some((12, 0, 345)));
        for bad in [
            "",
            "1.2",
            "1.2.3.4",
            "1.2.x",
            "v1.2.3",
            "1..3",
            "1.2.3 ",
            "-1.2.3",
            "1.2.123456",
            "+1.2.3",
        ] {
            assert_eq!(parse_version(bad), None, "{bad}");
        }
    }

    #[test]
    fn note_names_a_newer_version_only_when_it_is_one() {
        let d = tempfile::tempdir().unwrap();
        let f = d.path().join("publish.json");
        let none = info(&f, "0.2.0", "1a2b3c4d");
        assert_eq!(
            none,
            json!({"version": "0.2.0", "commit": "1a2b3c4d", "latest": null, "newer": false,
            "checked_at": null, "command": COMMAND})
        );
        std::fs::write(
            &f,
            r#"{"service": "publish", "checked_at": 1796400000, "latest": "0.10.0"}"#,
        )
        .unwrap();
        let v = info(&f, "0.2.0", "1a2b3c4d");
        assert_eq!(
            (
                v["latest"].as_str(),
                v["newer"].as_bool(),
                v["checked_at"].as_i64()
            ),
            (Some("0.10.0"), Some(true), Some(1796400000))
        );
        for same_or_older in ["0.2.0", "0.1.9"] {
            std::fs::write(&f, format!(r#"{{"latest": "{same_or_older}"}}"#)).unwrap();
            assert_eq!(info(&f, "0.2.0", "x")["newer"], false);
        }
    }

    #[test]
    fn a_note_that_is_not_as_expected_shows_nothing() {
        let d = tempfile::tempdir().unwrap();
        let f = d.path().join("publish.json");
        let long = format!(r#"{{"latest": "9.9.9", "pad": "{}"}}"#, "x".repeat(5000));
        for bad in [
            "",
            "not json",
            r#"{"latest": 3}"#,
            r#"{"latest": "<b>9.9.9</b>"}"#,
            r#"{"latest": "9.9.9; rm -rf /"}"#,
            r#"["9.9.9"]"#,
            long.as_str(),
        ] {
            std::fs::write(&f, bad).unwrap();
            let v = info(&f, "0.2.0", "x");
            assert_eq!(
                (v["latest"].is_null(), v["newer"].as_bool()),
                (true, Some(false)),
                "{bad}"
            );
        }
        assert_eq!(info(d.path(), "0.2.0", "x")["latest"], Value::Null);
    }
}
