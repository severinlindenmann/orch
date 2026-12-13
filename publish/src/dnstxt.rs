//! The TXT entries of one DNS name, asked from the machine's own resolvers (`/etc/resolv.conf`).
//! The system's name lookup only answers addresses, and `domains` needs TXT to see who owns a name. Small on
//! purpose: one question, UDP first, TCP when the answer was cut. Every answer is read with bounds checks; a
//! broken or unexpected one counts as "no entry".
use std::net::{IpAddr, SocketAddr};
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

const TYPE_TXT: u16 = 16;
const TRY_SECS: u64 = 2;

/// Up to three resolvers named in resolv.conf text.
pub fn servers(resolv_conf: &str) -> Vec<SocketAddr> {
    resolv_conf
        .lines()
        .filter_map(|l| l.trim().strip_prefix("nameserver"))
        .filter_map(|r| {
            // an IPv6 scope (`fe80::1%eth0`) is not needed for the resolvers a server uses
            r.trim().split('%').next()?.parse::<IpAddr>().ok()
        })
        .map(|ip| SocketAddr::new(ip, 53))
        .take(3)
        .collect()
}

/// The question "TXT of `name`" as a DNS message; None when `name` is not a plain DNS name.
pub fn question(id: u16, name: &str) -> Option<Vec<u8>> {
    let mut m = Vec::with_capacity(32 + name.len());
    m.extend_from_slice(&id.to_be_bytes());
    // one question, recursion wanted
    m.extend_from_slice(&[0x01, 0x00, 0, 1, 0, 0, 0, 0, 0, 0]);
    for label in name.trim_end_matches('.').split('.') {
        if label.is_empty() || label.len() > 63 || !label.is_ascii() {
            return None;
        }
        m.push(label.len() as u8);
        m.extend_from_slice(label.as_bytes());
    }
    m.push(0);
    m.extend_from_slice(&TYPE_TXT.to_be_bytes());
    m.extend_from_slice(&[0, 1]); // class IN
    (m.len() <= 512).then_some(m)
}

/// The position after the name that starts at `at` (labels, or a pointer to an earlier name).
fn skip_name(m: &[u8], mut at: usize) -> Option<usize> {
    loop {
        let len = *m.get(at)? as usize;
        if len == 0 {
            return Some(at + 1);
        }
        if len & 0xC0 == 0xC0 {
            m.get(at + 1)?;
            return Some(at + 2);
        }
        if len > 63 {
            return None;
        }
        at += 1 + len;
    }
}

fn u16_at(m: &[u8], at: usize) -> Option<u16> {
    Some(u16::from_be_bytes([*m.get(at)?, *m.get(at + 1)?]))
}

/// Reads an answer to question `id`: `(cut short, TXT values)`. None when it is not a well-formed answer to
/// that question. A name that does not exist is an answer with no values.
pub fn parse(id: u16, m: &[u8]) -> Option<(bool, Vec<String>)> {
    if u16_at(m, 0)? != id {
        return None;
    }
    let flags = u16_at(m, 2)?;
    if flags & 0x8000 == 0 {
        return None; // not an answer
    }
    let truncated = flags & 0x0200 != 0;
    match flags & 0x000F {
        0 => {}
        3 => return Some((false, Vec::new())), // no such name
        _ => return None, // the resolver could not answer (failure, refused): not an answer about the name
    }
    let (questions, answers) = (u16_at(m, 4)?, u16_at(m, 6)?);
    let mut at = 12;
    for _ in 0..questions {
        at = skip_name(m, at)? + 4;
    }
    let mut out = Vec::new();
    for _ in 0..answers {
        at = skip_name(m, at)?;
        let kind = u16_at(m, at)?;
        let len = u16_at(m, at + 8)? as usize;
        let data = m.get(at + 10..at + 10 + len)?;
        at += 10 + len;
        if kind != TYPE_TXT {
            continue;
        }
        // one entry is a row of short strings, each with its length in front: joined, they are the value
        let (mut value, mut p) = (Vec::new(), 0);
        while p < data.len() {
            let n = data[p] as usize;
            value.extend_from_slice(data.get(p + 1..p + 1 + n)?);
            p += 1 + n;
        }
        out.push(String::from_utf8_lossy(&value).into_owned());
    }
    Some((truncated, out))
}

async fn over_udp(server: SocketAddr, q: &[u8]) -> Option<Vec<u8>> {
    let local: SocketAddr = if server.is_ipv4() {
        "0.0.0.0:0".parse().ok()?
    } else {
        "[::]:0".parse().ok()?
    };
    let s = tokio::net::UdpSocket::bind(local).await.ok()?;
    // connected: only an answer from the resolver we asked is read
    s.connect(server).await.ok()?;
    s.send(q).await.ok()?;
    let mut buf = vec![0u8; 4096];
    let n = s.recv(&mut buf).await.ok()?;
    buf.truncate(n);
    Some(buf)
}

async fn over_tcp(server: SocketAddr, q: &[u8]) -> Option<Vec<u8>> {
    let mut s = tokio::net::TcpStream::connect(server).await.ok()?;
    s.write_all(&(q.len() as u16).to_be_bytes()).await.ok()?;
    s.write_all(q).await.ok()?;
    let mut len = [0u8; 2];
    s.read_exact(&mut len).await.ok()?;
    let mut buf = vec![0u8; u16::from_be_bytes(len) as usize];
    s.read_exact(&mut buf).await.ok()?;
    Some(buf)
}

async fn ask(server: SocketAddr, name: &str) -> Option<Vec<String>> {
    let id: u16 = rand::random();
    let q = question(id, name)?;
    let wait = Duration::from_secs(TRY_SECS);
    let m = tokio::time::timeout(wait, over_udp(server, &q))
        .await
        .ok()??;
    match parse(id, &m)? {
        (false, values) => Some(values),
        (true, _) => {
            let m = tokio::time::timeout(wait, over_tcp(server, &q))
                .await
                .ok()??;
            parse(id, &m).map(|(_, values)| values)
        }
    }
}

/// The TXT values of `name` (empty when it has none); None when no resolver answered.
pub async fn txt_answer(name: &str) -> Option<Vec<String>> {
    let conf = std::fs::read_to_string("/etc/resolv.conf").unwrap_or_default();
    for server in servers(&conf) {
        if let Some(values) = ask(server, name).await {
            return Some(values);
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    /// An answer to `question(id, name)` with these records `(type, data)`.
    fn answer(id: u16, name: &str, flags: u16, records: &[(u16, Vec<u8>)]) -> Vec<u8> {
        let mut m = question(id, name).unwrap();
        m[2..4].copy_from_slice(&(0x8000 | flags).to_be_bytes());
        m[6..8].copy_from_slice(&(records.len() as u16).to_be_bytes());
        for (kind, data) in records {
            m.extend_from_slice(&[0xC0, 12]); // the name: a pointer to the question
            m.extend_from_slice(&kind.to_be_bytes());
            m.extend_from_slice(&[0, 1, 0, 0, 0, 60]);
            m.extend_from_slice(&(data.len() as u16).to_be_bytes());
            m.extend_from_slice(data);
        }
        m
    }

    fn strings(parts: &[&str]) -> Vec<u8> {
        parts
            .iter()
            .flat_map(|p| [&[p.len() as u8][..], p.as_bytes()].concat())
            .collect()
    }

    #[test]
    fn resolvers_come_from_resolv_conf() {
        let conf = "# comment\nsearch lan\nnameserver 127.0.0.53\nnameserver 2001:db8::1\nnameserver nonsense\nnameserver 10.0.0.1\nnameserver 10.0.0.2\n";
        let s = servers(conf);
        assert_eq!(s.len(), 3);
        assert_eq!(s[0], "127.0.0.53:53".parse().unwrap());
        assert_eq!(s[1], "[2001:db8::1]:53".parse().unwrap());
        assert!(servers("").is_empty());
    }

    #[test]
    fn the_question_is_a_plain_txt_query() {
        let q = question(0x1234, "_orch-publish.a.example.").unwrap();
        assert_eq!(&q[..2], &[0x12, 0x34]);
        assert_eq!(q[12], 13);
        assert_eq!(&q[q.len() - 4..], &[0, 16, 0, 1]);
        assert!(question(1, "a..b").is_none());
        assert!(question(1, &"a".repeat(64)).is_none());
        assert!(question(1, "tr\u{e4}vel.example").is_none());
    }

    #[test]
    fn txt_values_are_read_and_other_records_skipped() {
        let m = answer(
            7,
            "_orch-publish.a.example",
            0,
            &[
                (5, vec![1, b'x', 0]), // a CNAME on the way
                (16, strings(&["orch-publish=", "abc"])),
                (16, strings(&["v=spf1 -all"])),
            ],
        );
        assert_eq!(
            parse(7, &m),
            Some((false, vec!["orch-publish=abc".into(), "v=spf1 -all".into()]))
        );
        // another question's answer, a question, a cut answer, a name that does not exist
        assert_eq!(parse(8, &m), None);
        assert_eq!(parse(7, &question(7, "a.example").unwrap()), None);
        let cut = answer(7, "a.example", 0x0200, &[]);
        assert_eq!(parse(7, &cut), Some((true, vec![])));
        let missing = answer(7, "a.example", 3, &[(16, strings(&["x"]))]);
        assert_eq!(parse(7, &missing), Some((false, vec![])));
        // a resolver failure or refusal says nothing about the name (ORCH-3687: never a missed proof)
        assert_eq!(parse(7, &answer(7, "a.example", 2, &[])), None);
        assert_eq!(parse(7, &answer(7, "a.example", 5, &[])), None);
    }

    #[test]
    fn broken_answers_are_refused_without_a_panic() {
        let m = answer(7, "a.example", 0, &[(16, strings(&["orch-publish=abc"]))]);
        // every cut of a good answer, and every single flipped byte, is read without a panic
        for n in 0..m.len() {
            assert_eq!(parse(7, &m[..n]), None, "cut at {n}");
        }
        for i in 0..m.len() {
            let mut b = m.clone();
            b[i] ^= 0xFF;
            let _ = parse(7, &b);
        }
        // a string that claims more bytes than the record has
        let lie = answer(7, "a.example", 0, &[(16, vec![200, b'x'])]);
        assert_eq!(parse(7, &lie), None);
        // a record that claims more bytes than the message has
        let mut long = answer(7, "a.example", 0, &[(16, strings(&["x"]))]);
        let at = long.len() - 4;
        long[at..at + 2].copy_from_slice(&[0xFF, 0xFF]);
        assert_eq!(parse(7, &long), None);
    }
}
